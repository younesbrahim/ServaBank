"""Customer beneficiary/scheduling APIs and staff risk/ISO 20022 workbench.

ISO 20022 payloads are generated for review/export only. This module deliberately
contains no live payment-provider transport or settlement capability.
"""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from xml.etree.ElementTree import Element, SubElement, tostring
from uuid import uuid4
import json
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from app.schemas.requests import StrictRequestModel
from app.database import transaction, managed_connection, DB_BACKEND
from app.services.audit_chain import append_audit

class BeneficiaryVerifyIn(StrictRequestModel):
    account_number: str = Field(min_length=5, max_length=40)
    nickname: str = Field(min_length=1, max_length=60)

class ScheduleIn(StrictRequestModel):
    source_account_id: int = Field(gt=0)
    beneficiary_id: int = Field(gt=0)
    amount: str = Field(min_length=1, max_length=24)
    run_at: datetime
    frequency: str = Field(default="ONCE", pattern=r"^(ONCE|WEEKLY|MONTHLY)$")

class LimitIn(StrictRequestModel):
    daily_limit: str = Field(min_length=1, max_length=24)
    monthly_limit: str = Field(min_length=1, max_length=24)
    currency: str = Field(default='DZD', pattern=r'^[A-Z]{3}$')

class ReviewAlertIn(StrictRequestModel):
    decision: str = Field(pattern=r"^(CLEARED|BLOCKED)$")
    note: str = Field(default="", max_length=300)


def _cents(value: str) -> int:
    try:
        raw = Decimal(value)
        amount = raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise HTTPException(422, "Montant invalide")
    if not raw.is_finite() or raw != amount:
        raise HTTPException(422, "Utilisez au maximum deux chiffres après la virgule")
    if not amount.is_finite() or amount <= 0:
        raise HTTPException(422, "Le montant doit être supérieur à zéro")
    if amount > Decimal('99999999999999.99'):
        raise HTTPException(422, "Le montant dépasse la limite technique autorisée")
    return int(amount * 100)


def _audit(con, user_id: int, action: str, entity_type: str, entity_id: int | None, details: str = ''):
    # Every digital-banking audit event must participate in the tamper-evident
    # chain. append_audit joins the caller's transaction when one is active,
    # so the business change and its audit hash commit or roll back together.
    return append_audit(con, user_id, action, entity_type, entity_id, details[:500])


def check_customer_transfer_limit(con, client_id: int, cents: int, currency: str = "DZD"):
    """Enforce customer-specific daily/monthly limits over submitted requests."""
    if not con.execute("SELECT 1 FROM currencies WHERE code=? AND active=1", (currency,)).fetchone():
        raise HTTPException(422, "Devise inactive ou inconnue")
    con.execute("INSERT INTO transfer_limits(client_id,currency) VALUES(?,?) ON CONFLICT(client_id,currency) DO NOTHING", (client_id,currency))
    lock_sql = "SELECT daily_limit_cents,monthly_limit_cents FROM transfer_limits WHERE client_id=? AND currency=?"
    if DB_BACKEND == 'postgresql': lock_sql += " FOR UPDATE"
    row = con.execute(lock_sql, (client_id,currency)).fetchone()
    daily_limit = int(row['daily_limit_cents']) if row else 50_000_000
    monthly_limit = int(row['monthly_limit_cents']) if row else 300_000_000
    daily = con.execute("SELECT COALESCE(SUM(r.amount_cents),0) total FROM approval_requests r JOIN users u ON u.id=r.requested_by WHERE u.client_id=? AND r.currency=? AND r.created_at>=? AND r.status<>'REJECTED'", (client_id, currency, datetime.now().strftime('%Y-%m-%d 00:00:00'))).fetchone()['total']
    monthly = con.execute("SELECT COALESCE(SUM(r.amount_cents),0) total FROM approval_requests r JOIN users u ON u.id=r.requested_by WHERE u.client_id=? AND r.currency=? AND r.created_at>=? AND r.status<>'REJECTED'", (client_id, currency, datetime.now().strftime('%Y-%m-01 00:00:00'))).fetchone()['total']
    if int(daily or 0) + cents > daily_limit:
        raise HTTPException(429, f"Limite quotidienne dépassée ({daily_limit/100:.2f})")
    if int(monthly or 0) + cents > monthly_limit:
        raise HTTPException(429, f"Limite mensuelle dépassée ({monthly_limit/100:.2f})")


def record_transfer_risk(con, *, user_id: int, approval_id: int, cents: int, source_balance: int, beneficiary_created_at: str | None):
    reasons=[]; score=0
    if cents >= 500_000_00:
        score += 35; reasons.append("Montant élevé (>= 500 000)")
    if source_balance and cents >= int(source_balance * 0.75):
        score += 25; reasons.append("Montant supérieur à 75% du solde disponible")
    recent = con.execute("SELECT COUNT(*) n FROM approval_requests WHERE requested_by=? AND created_at>=?", (user_id, (datetime.now()-timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S'))).fetchone()['n']
    if int(recent or 0) >= 4:
        score += 25; reasons.append("Fréquence élevée: au moins 4 demandes en une heure")
    if beneficiary_created_at:
        try:
            age = datetime.now() - datetime.fromisoformat(str(beneficiary_created_at).replace('Z','+00:00')).replace(tzinfo=None)
            if age < timedelta(hours=24):
                score += 20; reasons.append("Bénéficiaire ajouté depuis moins de 24 heures")
        except ValueError:
            pass
    if score >= 40:
        level = 'CRITICAL' if score >= 80 else 'HIGH' if score >= 65 else 'MEDIUM'
        con.execute("INSERT INTO fraud_alerts(reference,user_id,approval_id,score,risk_level,reasons) VALUES(?,?,?,?,?,?)",
                    ('FR-'+uuid4().hex[:12].upper(), user_id, approval_id, min(score,100), level, json.dumps(reasons, ensure_ascii=False)))
        con.execute("INSERT INTO security_events(user_id,event_type,severity,details) VALUES(?,?,?,?)",
                    (user_id,'TRANSFER_RISK_FLAGGED', 'CRITICAL' if level=='CRITICAL' else 'WARNING', f"Approval {approval_id}; score={score}; {', '.join(reasons)}"))
    return score, reasons


def _pain001(row, source, destination):
    ns = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09"
    root = Element(f"{{{ns}}}Document")
    init = SubElement(root, f"{{{ns}}}CstmrCdtTrfInitn")
    grp = SubElement(init, f"{{{ns}}}GrpHdr")
    SubElement(grp, f"{{{ns}}}MsgId").text = row['reference']
    SubElement(grp, f"{{{ns}}}CreDtTm").text = datetime.now(timezone.utc).isoformat(timespec='seconds')
    SubElement(grp, f"{{{ns}}}NbOfTxs").text = "1"
    SubElement(grp, f"{{{ns}}}CtrlSum").text = f"{row['amount_cents']/100:.2f}"
    initg = SubElement(grp, f"{{{ns}}}InitgPty"); SubElement(initg, f"{{{ns}}}Nm").text = "SEREVA BANK SIMULATION"
    pmt = SubElement(init, f"{{{ns}}}PmtInf")
    SubElement(pmt, f"{{{ns}}}PmtInfId").text = row['reference']
    SubElement(pmt, f"{{{ns}}}PmtMtd").text = "TRF"
    SubElement(pmt, f"{{{ns}}}NbOfTxs").text = "1"
    amt = SubElement(pmt, f"{{{ns}}}CtrlSum"); amt.text = f"{row['amount_cents']/100:.2f}"
    req = SubElement(pmt, f"{{{ns}}}ReqdExctnDt"); SubElement(req, f"{{{ns}}}Dt").text = datetime.now(timezone.utc).date().isoformat()
    debtor = SubElement(pmt, f"{{{ns}}}Dbtr"); SubElement(debtor, f"{{{ns}}}Nm").text = source['holder']
    dbacct = SubElement(pmt, f"{{{ns}}}DbtrAcct"); dbid = SubElement(dbacct, f"{{{ns}}}Id"); SubElement(dbid, f"{{{ns}}}Othr").append(_text(ns,'Id',source['account_number']))
    dbagent = SubElement(pmt, f"{{{ns}}}DbtrAgt"); dbfi = SubElement(dbagent, f"{{{ns}}}FinInstnId"); dbo = SubElement(dbfi, f"{{{ns}}}Othr"); SubElement(dbo, f"{{{ns}}}Id").text = "UNCONFIGURED-DEBTOR-AGENT"; dbscheme = SubElement(dbo, f"{{{ns}}}SchmeNm"); SubElement(dbscheme, f"{{{ns}}}Prtry").text = "SEREVA-SIMULATION"
    tx = SubElement(pmt, f"{{{ns}}}CdtTrfTxInf")
    pid = SubElement(tx, f"{{{ns}}}PmtId"); SubElement(pid, f"{{{ns}}}EndToEndId").text = row['reference']
    a = SubElement(tx, f"{{{ns}}}Amt"); SubElement(a, f"{{{ns}}}InstdAmt", Ccy=row['currency']).text = f"{row['amount_cents']/100:.2f}"
    SubElement(tx, f"{{{ns}}}ChrgBr").text = "SHAR"
    cdagent = SubElement(tx, f"{{{ns}}}CdtrAgt"); cdfi = SubElement(cdagent, f"{{{ns}}}FinInstnId"); cdo = SubElement(cdfi, f"{{{ns}}}Othr"); SubElement(cdo, f"{{{ns}}}Id").text = "UNCONFIGURED-CREDITOR-AGENT"; cdscheme = SubElement(cdo, f"{{{ns}}}SchmeNm"); SubElement(cdscheme, f"{{{ns}}}Prtry").text = "SEREVA-SIMULATION"
    creditor = SubElement(tx, f"{{{ns}}}Cdtr"); SubElement(creditor, f"{{{ns}}}Nm").text = destination['holder']
    ca = SubElement(tx, f"{{{ns}}}CdtrAcct"); ci = SubElement(ca, f"{{{ns}}}Id"); oth = SubElement(ci, f"{{{ns}}}Othr"); SubElement(oth, f"{{{ns}}}Id").text = destination['account_number']
    description = row['description'] if 'description' in row.keys() else ''
    if description:
        rem = SubElement(tx, f"{{{ns}}}RmtInf"); SubElement(rem, f"{{{ns}}}Ustrd").text = description[:140]
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + tostring(root, encoding='unicode')

def _text(ns, tag, value):
    from xml.etree.ElementTree import Element
    el=Element(f"{{{ns}}}{tag}"); el.text=value; return el


def build_digital_banking_router(current_user, require_roles):
    router=APIRouter(tags=["Digital banking controls"])
    @router.get('/api/customer/beneficiaries')
    def beneficiaries(user=Depends(require_roles('CUSTOMER'))):
        with managed_connection() as con:
            rows=con.execute("SELECT id,nickname,account_number,holder_name_snapshot,currency,status,verified_at,created_at FROM beneficiaries WHERE user_id=? ORDER BY created_at DESC",(user['id'],)).fetchall()
        return [dict(r) for r in rows]

    @router.post('/api/customer/beneficiaries/verify')
    def verify_beneficiary(body: BeneficiaryVerifyIn,user=Depends(require_roles('CUSTOMER'))):
        number=body.account_number.strip().upper()
        with managed_connection() as con:
            dest=con.execute("SELECT a.id,a.account_number,a.currency,a.status,a.branch_id,c.first_name,c.last_name FROM accounts a JOIN clients c ON c.id=a.client_id WHERE a.account_number=?",(number,)).fetchone()
            own=con.execute("SELECT id FROM accounts WHERE account_number=? AND client_id=?",(number,user.get('client_id'))).fetchone()
        if not dest or dest['status']!='ACTIVE': raise HTTPException(404,'Compte bénéficiaire actif introuvable')
        if own: raise HTTPException(400,'Vous ne pouvez pas vous ajouter comme bénéficiaire')
        return {'verified':True,'account_number':dest['account_number'],'holder_name':f"{dest['first_name']} {dest['last_name'][0]}.",'currency':dest['currency'],'branch_match':None}

    @router.post('/api/customer/beneficiaries',status_code=201)
    def save_beneficiary(body: BeneficiaryVerifyIn,user=Depends(require_roles('CUSTOMER'))):
        with transaction() as con:
            dest=con.execute("SELECT a.id,a.account_number,a.currency,a.status,c.first_name,c.last_name FROM accounts a JOIN clients c ON c.id=a.client_id WHERE a.account_number=?",(body.account_number.strip().upper(),)).fetchone()
            own=con.execute("SELECT id FROM accounts WHERE account_number=? AND client_id=?",(body.account_number.strip().upper(),user.get('client_id'))).fetchone()
            if not dest or dest['status']!='ACTIVE' or own: raise HTTPException(400,'Impossible de vérifier ce compte bénéficiaire')
            try:
                cur=con.execute("INSERT INTO beneficiaries(user_id,destination_account_id,nickname,account_number,holder_name_snapshot,currency) VALUES(?,?,?,?,?,?)",(user['id'],dest['id'],body.nickname.strip(),dest['account_number'],f"{dest['first_name']} {dest['last_name'][0]}.",dest['currency']))
                _audit(con,user['id'],'BENEFICIARY_CREATED','BENEFICIARY',cur.lastrowid,f"nickname={body.nickname.strip()}; account={dest['account_number']}")
            except Exception as exc:
                if 'unique' in str(exc).lower(): raise HTTPException(409,'Ce bénéficiaire existe déjà') from exc
                raise
        return {'id':cur.lastrowid,'nickname':body.nickname.strip(),'account_number':dest['account_number'],'holder_name':f"{dest['first_name']} {dest['last_name'][0]}.",'currency':dest['currency'],'status':'VERIFIED'}

    @router.delete('/api/customer/beneficiaries/{beneficiary_id}')
    def delete_beneficiary(beneficiary_id:int,user=Depends(require_roles('CUSTOMER'))):
        with transaction() as con:
            # Check ownership before inspecting related schedules. Otherwise a
            # caller can distinguish another customer's beneficiary IDs by
            # observing 409 (in-use) versus 404 (missing), and failed attempts
            # pollute the audit trail.
            owned = con.execute(
                "SELECT id FROM beneficiaries WHERE id=? AND user_id=?",
                (beneficiary_id,user['id']),
            ).fetchone()
            if not owned:
                raise HTTPException(404,'Bénéficiaire introuvable')
            if con.execute("SELECT 1 FROM scheduled_transfers WHERE beneficiary_id=? AND status IN ('ACTIVE','PAUSED')",(beneficiary_id,)).fetchone():
                raise HTTPException(409,'Ce bénéficiaire est utilisé par une planification active; annulez-la avant suppression')
            cur=con.execute("DELETE FROM beneficiaries WHERE id=? AND user_id=?",(beneficiary_id,user['id']))
            if cur.rowcount!=1: raise HTTPException(404,'Bénéficiaire introuvable')
            _audit(con,user['id'],'BENEFICIARY_DELETED','BENEFICIARY',beneficiary_id)
        return {'deleted':True}

    @router.get('/api/customer/transfer-limits')
    def my_limits(currency:str=Query('DZD',pattern=r'^[A-Z]{3}$'),user=Depends(require_roles('CUSTOMER'))):
        with managed_connection() as con:
            if not con.execute("SELECT 1 FROM currencies WHERE code=? AND active=1", (currency,)).fetchone():
                raise HTTPException(422, "Devise inactive ou inconnue")
            row=con.execute("SELECT daily_limit_cents,monthly_limit_cents FROM transfer_limits WHERE client_id=? AND currency=?",(user.get('client_id'),currency)).fetchone()
            daily_limit=int(row['daily_limit_cents']) if row else 50_000_000
            monthly_limit=int(row['monthly_limit_cents']) if row else 300_000_000
            daily_used=con.execute("SELECT COALESCE(SUM(r.amount_cents),0) total FROM approval_requests r JOIN users u ON u.id=r.requested_by WHERE u.client_id=? AND r.currency=? AND r.created_at>=? AND r.status<>'REJECTED'",(user.get('client_id'),currency,datetime.now().strftime('%Y-%m-%d 00:00:00'))).fetchone()['total']
            monthly_used=con.execute("SELECT COALESCE(SUM(r.amount_cents),0) total FROM approval_requests r JOIN users u ON u.id=r.requested_by WHERE u.client_id=? AND r.currency=? AND r.created_at>=? AND r.status<>'REJECTED'",(user.get('client_id'),currency,datetime.now().strftime('%Y-%m-01 00:00:00'))).fetchone()['total']
        return {'daily_limit':daily_limit/100,'monthly_limit':monthly_limit/100,'daily_used':int(daily_used or 0)/100,'monthly_used':int(monthly_used or 0)/100,'daily_remaining':max(0,daily_limit-int(daily_used or 0))/100,'monthly_remaining':max(0,monthly_limit-int(monthly_used or 0))/100,'currency':currency,'scope':'separate per-currency limits; default limits apply independently to each currency'}

    @router.post('/api/customer/scheduled-transfers',status_code=201)
    def create_schedule(body:ScheduleIn,user=Depends(require_roles('CUSTOMER'))):
        cents=_cents(body.amount); run=body.run_at
        if run.tzinfo is None: run=run.replace(tzinfo=timezone.utc)
        if run <= datetime.now(timezone.utc): raise HTTPException(422,'La date doit être dans le futur')
        with transaction() as con:
            src=con.execute("SELECT id,currency,status,branch_id,balance_cents FROM accounts WHERE id=? AND client_id=?",(body.source_account_id,user.get('client_id'))).fetchone()
            ben=con.execute("SELECT b.*,a.status AS account_status,a.branch_id AS destination_branch FROM beneficiaries b JOIN accounts a ON a.id=b.destination_account_id WHERE b.id=? AND b.user_id=?",(body.beneficiary_id,user['id'])).fetchone()
            if not src or src['status']!='ACTIVE' or not ben or ben['status']!='VERIFIED' or ben['account_status']!='ACTIVE': raise HTTPException(400,'Compte source ou bénéficiaire invalide')
            if src['currency']!=ben['currency'] or src['branch_id']!=ben['destination_branch']: raise HTTPException(409,'Devise ou agence incompatible')
            if src['balance_cents']<cents: raise HTTPException(400,'Solde actuellement insuffisant')
            ref='ST-'+uuid4().hex[:12].upper()
            cur=con.execute("INSERT INTO scheduled_transfers(reference,user_id,source_account_id,beneficiary_id,amount_cents,currency,frequency,next_run_at) VALUES(?,?,?,?,?,?,?,?)",(ref,user['id'],src['id'],ben['id'],cents,src['currency'],body.frequency,run.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')))
            _audit(con,user['id'],'SCHEDULED_TRANSFER_CREATED','SCHEDULED_TRANSFER',cur.lastrowid,ref)
        return {'id':cur.lastrowid,'reference':ref,'status':'ACTIVE','next_run_at':run.isoformat(),'message':'Planification enregistrée. Une demande de validation sera créée à échéance; aucun débit automatique.'}

    @router.get('/api/customer/scheduled-transfers')
    def schedules(user=Depends(require_roles('CUSTOMER'))):
        with managed_connection() as con:
            rows=con.execute("SELECT s.id,s.reference,s.amount_cents/100.0 amount,s.currency,s.frequency,s.next_run_at,s.status,s.last_run_at,b.nickname,b.account_number FROM scheduled_transfers s JOIN beneficiaries b ON b.id=s.beneficiary_id WHERE s.user_id=? ORDER BY s.created_at DESC",(user['id'],)).fetchall()
        return [dict(r) for r in rows]

    @router.patch('/api/customer/scheduled-transfers/{schedule_id}/{action}')
    def schedule_action(schedule_id:int,action:str,user=Depends(require_roles('CUSTOMER'))):
        mapping={'pause':'PAUSED','resume':'ACTIVE','cancel':'CANCELLED'}
        if action not in mapping: raise HTTPException(400,'Action invalide')
        with transaction() as con:
            cur=con.execute("UPDATE scheduled_transfers SET status=? WHERE id=? AND user_id=? AND status IN ('ACTIVE','PAUSED')",(mapping[action],schedule_id,user['id']))
            if cur.rowcount!=1: raise HTTPException(404,'Planification introuvable ou déjà terminée')
            _audit(con,user['id'],'SCHEDULED_TRANSFER_'+action.upper(),'SCHEDULED_TRANSFER',schedule_id,mapping[action])
        return {'status':mapping[action]}

    @router.post('/api/admin/scheduled-transfers/process-due')
    def process_due(user=Depends(require_roles('ADMIN','MANAGER'))):
        now=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'); created=[]
        with transaction() as con:
            due_sql="SELECT s.*,b.destination_account_id,b.nickname,b.status beneficiary_status,b.created_at beneficiary_created_at,a.branch_id FROM scheduled_transfers s JOIN beneficiaries b ON b.id=s.beneficiary_id JOIN accounts a ON a.id=s.source_account_id WHERE s.status='ACTIVE' AND s.next_run_at<=?"
            due_args=[now]
            if user['role']!='ADMIN': due_sql+=' AND a.branch_id=?'; due_args.append(user.get('branch_id'))
            due_sql += " ORDER BY s.next_run_at LIMIT 100"
            if DB_BACKEND == 'postgresql': due_sql += " FOR UPDATE OF s SKIP LOCKED"
            due=con.execute(due_sql,due_args).fetchall()
            for s in due:
                src=con.execute("SELECT * FROM accounts WHERE id=?",(s['source_account_id'],)).fetchone(); dst=con.execute("SELECT * FROM accounts WHERE id=?",(s['destination_account_id'],)).fetchone()
                if not src or not dst or s['beneficiary_status']!='VERIFIED' or src['status']!='ACTIVE' or dst['status']!='ACTIVE' or src['branch_id']!=dst['branch_id'] or src['currency']!=dst['currency'] or src['balance_cents']<s['amount_cents']:
                    con.execute("UPDATE scheduled_transfers SET status='PAUSED',last_run_at=? WHERE id=?",(now,s['id'])); continue
                try:
                    check_customer_transfer_limit(con, con.execute("SELECT client_id FROM users WHERE id=?",(s['user_id'],)).fetchone()['client_id'], s['amount_cents'], s['currency'])
                except HTTPException:
                    con.execute("UPDATE scheduled_transfers SET status='PAUSED',last_run_at=? WHERE id=?",(now,s['id'])); continue
                ref='AP-'+uuid4().hex[:12].upper(); idem=f"schedule:{s['id']}:{s['next_run_at']}"
                req=hashlib_sha(f"{s['source_account_id']}:{s['destination_account_id']}:{s['amount_cents']}")
                cur=con.execute("INSERT INTO approval_requests(reference,request_type,source_account_id,destination_account_id,amount_cents,description,idempotency_key,request_hash,requested_by,currency) VALUES(?,?,?,?,?,?,?,?,?,?)",(ref,'TRANSFER',src['id'],dst['id'],s['amount_cents'],f"Scheduled transfer {s['reference']}",idem,req,s['user_id'],s['currency']))
                record_transfer_risk(con,user_id=s['user_id'],approval_id=cur.lastrowid,cents=s['amount_cents'],source_balance=src['balance_cents'],beneficiary_created_at=s['beneficiary_created_at'])
                if s['frequency']=='ONCE': con.execute("UPDATE scheduled_transfers SET status='COMPLETED',last_run_at=?,last_approval_id=? WHERE id=?",(now,cur.lastrowid,s['id']))
                else:
                    next_dt=datetime.fromisoformat(s['next_run_at'])
                    next_dt += timedelta(days=7 if s['frequency']=='WEEKLY' else 30)
                    con.execute("UPDATE scheduled_transfers SET next_run_at=?,last_run_at=?,last_approval_id=? WHERE id=?",(next_dt.strftime('%Y-%m-%d %H:%M:%S'),now,cur.lastrowid,s['id']))
                con.execute("INSERT INTO notifications(user_id,category,title,message,entity_type,entity_id) VALUES(?,?,?,?,?,?)",(s['user_id'],'APPROVAL','Virement programmé arrivé à échéance',f'La demande {ref} a été créée et attend une validation. Aucun solde n’a été modifié.','APPROVAL_REQUEST',cur.lastrowid))
                staff=con.execute("SELECT id FROM users WHERE active=1 AND role IN ('ADMIN','MANAGER') AND (role='ADMIN' OR branch_id=?)",(src['branch_id'],)).fetchall()
                for staff_user in staff:
                    con.execute("INSERT INTO notifications(user_id,category,title,message,entity_type,entity_id) VALUES(?,?,?,?,?,?)",(staff_user['id'],'APPROVAL','Virement programmé à valider',f'La demande {ref} créée depuis une échéance nécessite une validation.','APPROVAL_REQUEST',cur.lastrowid))
                _audit(con,user['id'],'SCHEDULED_TRANSFER_DUE_PROCESSED','SCHEDULED_TRANSFER',s['id'],f"approval={ref}")
                created.append({'schedule_id':s['id'],'approval_reference':ref,'approval_id':cur.lastrowid})
        return {'created':created,'count':len(created),'note':'Created approval requests only; no funds were debited.'}

    @router.get('/api/admin/transfer-limits')
    def limits_list(q:str=Query('',max_length=100),currency:str=Query('DZD',pattern=r'^[A-Z]{3}$'),limit:int=Query(500,ge=1,le=500),user=Depends(require_roles('ADMIN','MANAGER'))):
        with managed_connection() as con:
            if not con.execute("SELECT 1 FROM currencies WHERE code=? AND active=1", (currency,)).fetchone():
                raise HTTPException(422, "Devise inactive ou inconnue")
            sql="SELECT c.id client_id,c.customer_number,c.first_name,c.last_name,c.email,COALESCE(l.daily_limit_cents,50000000)/100.0 daily_limit,COALESCE(l.monthly_limit_cents,300000000)/100.0 monthly_limit FROM clients c LEFT JOIN transfer_limits l ON l.client_id=c.id AND l.currency=? WHERE lower(c.customer_number||' '||c.first_name||' '||c.last_name||' '||c.email) LIKE ?"
            args=[currency,'%'+q.strip().lower()+'%']
            if user['role']!='ADMIN': sql+=' AND c.branch_id=?'; args.append(user.get('branch_id'))
            rows=con.execute(sql+" ORDER BY c.last_name,c.first_name,c.id LIMIT ?",[*args,limit]).fetchall()
        return [dict(r) for r in rows]

    @router.put('/api/admin/transfer-limits/{client_id}')
    def set_limits(client_id:int,body:LimitIn,user=Depends(require_roles('ADMIN'))):
        daily=_cents(body.daily_limit); monthly=_cents(body.monthly_limit)
        if monthly<daily: raise HTTPException(422,'La limite mensuelle doit être supérieure ou égale à la limite quotidienne')
        with transaction() as con:
            if not con.execute('SELECT id FROM clients WHERE id=?',(client_id,)).fetchone(): raise HTTPException(404,'Client introuvable')
            if not con.execute("SELECT 1 FROM currencies WHERE code=? AND active=1", (body.currency,)).fetchone():
                raise HTTPException(422, "Devise inactive ou inconnue")
            con.execute("INSERT INTO transfer_limits(client_id,currency,daily_limit_cents,monthly_limit_cents,updated_by) VALUES(?,?,?,?,?) ON CONFLICT(client_id,currency) DO UPDATE SET daily_limit_cents=excluded.daily_limit_cents,monthly_limit_cents=excluded.monthly_limit_cents,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",(client_id,body.currency,daily,monthly,user['id']))
            _audit(con,user['id'],'CUSTOMER_TRANSFER_LIMIT_UPDATED','CLIENT',client_id,f"currency={body.currency}; daily={daily}; monthly={monthly}")
        return {'client_id':client_id,'currency':body.currency,'daily_limit':daily/100,'monthly_limit':monthly/100}

    @router.get('/api/admin/fraud-alerts')
    def fraud_alerts(status:str='OPEN',q:str=Query('',max_length=120),user=Depends(require_roles('ADMIN','MANAGER'))):
        if status not in ('OPEN','CLEARED','BLOCKED','ALL'): raise HTTPException(400,'Filtre invalide')
        sql="SELECT f.*,u.username,c.customer_number,c.first_name,c.last_name,r.reference AS approval_reference FROM fraud_alerts f JOIN users u ON u.id=f.user_id LEFT JOIN clients c ON c.id=u.client_id LEFT JOIN approval_requests r ON r.id=f.approval_id LEFT JOIN accounts a ON a.id=r.source_account_id"
        clauses=[]; args=[]
        if user['role']!='ADMIN': clauses.append('a.branch_id=?'); args.append(user.get('branch_id'))
        if status!='ALL': clauses.append('f.status=?'); args.append(status)
        if q.strip(): clauses.append("LOWER(f.reference||' '||u.username||' '||COALESCE(r.reference,'')) LIKE ?"); args.append('%'+q.strip().lower()+'%')
        if clauses: sql+=' WHERE '+' AND '.join(clauses)
        sql+=' ORDER BY f.created_at DESC LIMIT 300'
        with managed_connection() as con: rows=con.execute(sql,args).fetchall()
        return [dict(r) for r in rows]

    @router.post('/api/admin/fraud-alerts/{alert_id}/review')
    def review_alert(alert_id:int,body:ReviewAlertIn,user=Depends(require_roles('ADMIN','MANAGER'))):
        with transaction() as con:
            alert=con.execute("SELECT f.id,a.branch_id FROM fraud_alerts f LEFT JOIN approval_requests r ON r.id=f.approval_id LEFT JOIN accounts a ON a.id=r.source_account_id WHERE f.id=? AND f.status='OPEN'",(alert_id,)).fetchone()
            if not alert: raise HTTPException(404,'Alerte introuvable ou déjà traitée')
            if user['role']!='ADMIN' and alert['branch_id']!=user.get('branch_id'): raise HTTPException(403,'Accès interdit à cette agence')
            cur=con.execute("UPDATE fraud_alerts SET status=?,reviewed_by=?,review_note=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=? AND status='OPEN'",(body.decision,user['id'],body.note,alert_id))
            if cur.rowcount!=1: raise HTTPException(409,'Alerte déjà traitée')
            append_audit(con,user['id'],'FRAUD_ALERT_REVIEWED','FRAUD_ALERT',alert_id,f"decision={body.decision}; note={body.note[:200]}")
        return {'status':body.decision}

    @router.get('/api/admin/iso20022/outbox')
    def iso_outbox(user=Depends(require_roles('ADMIN','MANAGER'))):
        with managed_connection() as con:
            sql="SELECT o.id,o.message_id,o.approval_id,o.message_type,o.status,o.created_at,o.exported_at,r.reference,r.amount_cents/100.0 amount,r.currency FROM iso20022_outbox o JOIN approval_requests r ON r.id=o.approval_id JOIN accounts a ON a.id=r.source_account_id"
            args=[]
            if user['role']!='ADMIN': sql+=' WHERE a.branch_id=?'; args.append(user.get('branch_id'))
            rows=con.execute(sql+" ORDER BY o.created_at DESC LIMIT 200",args).fetchall()
        return [dict(r) for r in rows]

    @router.post('/api/admin/iso20022/approval-requests/{approval_id}/pain001',status_code=201)
    def build_pain001(approval_id:int,user=Depends(require_roles('ADMIN','MANAGER'))):
        with transaction() as con:
            row=con.execute("SELECT * FROM approval_requests WHERE id=? AND status='APPROVED' AND request_type='TRANSFER' AND source_account_id IS NOT NULL AND destination_account_id IS NOT NULL",(approval_id,)).fetchone()
            if not row: raise HTTPException(404,'Demande approuvée introuvable')
            source_branch=con.execute("SELECT branch_id FROM accounts WHERE id=?",(row['source_account_id'],)).fetchone()
            if user['role']!='ADMIN' and (not source_branch or source_branch['branch_id']!=user.get('branch_id')): raise HTTPException(403,'Accès interdit à cette agence')
            existing=con.execute("SELECT id,message_id,status FROM iso20022_outbox WHERE approval_id=?",(approval_id,)).fetchone()
            if existing: return dict(existing)
            src=con.execute("SELECT a.account_number,c.first_name||' '||c.last_name holder FROM accounts a JOIN clients c ON c.id=a.client_id WHERE a.id=?",(row['source_account_id'],)).fetchone()
            dst=con.execute("SELECT a.account_number,c.first_name||' '||c.last_name holder FROM accounts a JOIN clients c ON c.id=a.client_id WHERE a.id=?",(row['destination_account_id'],)).fetchone()
            xml=_pain001(row,src,dst); msg='SEREVA-'+uuid4().hex.upper()
            cur=con.execute("INSERT INTO iso20022_outbox(message_id,approval_id,payload_xml,created_by) VALUES(?,?,?,?) ON CONFLICT(approval_id) DO NOTHING",(msg,approval_id,xml,user['id']))
            if cur.rowcount == 0:
                existing=con.execute("SELECT id,message_id,status FROM iso20022_outbox WHERE approval_id=?",(approval_id,)).fetchone()
                return dict(existing)
            _audit(con,user['id'],'ISO20022_DRAFT_CREATED','ISO20022_OUTBOX',cur.lastrowid,f"approval_id={approval_id}; message_type=pain.001.001.09")
        return {'id':cur.lastrowid,'message_id':msg,'message_type':'pain.001.001.09','status':'DRAFT','payload_xml':xml,'note':'Draft only; no payment provider has been contacted.'}

    @router.post('/api/admin/iso20022/outbox/{message_id}/mark-exported')
    def mark_iso_exported(message_id:str,user=Depends(require_roles('ADMIN','MANAGER'))):
        with transaction() as con:
            lock_clause = " FOR UPDATE OF o" if DB_BACKEND == 'postgresql' else ""
            row=con.execute("SELECT o.id,o.status,a.branch_id FROM iso20022_outbox o JOIN approval_requests r ON r.id=o.approval_id JOIN accounts a ON a.id=r.source_account_id WHERE o.message_id=?" + lock_clause,(message_id,)).fetchone()
            if not row: raise HTTPException(404,'Message introuvable')
            if user['role']!='ADMIN' and row['branch_id']!=user.get('branch_id'): raise HTTPException(403,'Accès interdit à cette agence')
            # Retrying the same administrative action is safe: an already
            # exported draft must not generate another audit event. The row
            # lock makes the transition and its audit event atomic on PostgreSQL.
            if row['status'] == 'EXPORTED':
                return {'message_id':message_id,'status':'EXPORTED','note':'Already marked as exported locally; not transmitted to a provider.'}
            if row['status'] not in ('DRAFT','READY'): raise HTTPException(409,'État du message incompatible avec un export')
            cur=con.execute("UPDATE iso20022_outbox SET status='EXPORTED',exported_at=CURRENT_TIMESTAMP WHERE id=? AND status IN ('DRAFT','READY')",(row['id'],))
            if cur.rowcount != 1: raise HTTPException(409,'État du message modifié; réessayez')
            append_audit(con,user['id'],'ISO20022_DRAFT_EXPORTED','ISO20022_OUTBOX',row['id'],'XML exported locally; no provider submission')
        return {'message_id':message_id,'status':'EXPORTED','note':'Marked as exported locally; not transmitted to a provider.'}

    @router.get('/api/admin/iso20022/outbox/{message_id}/xml')
    def get_iso_xml(message_id:str,user=Depends(require_roles('ADMIN','MANAGER'))):
        with managed_connection() as con:
            row=con.execute("SELECT o.payload_xml,a.branch_id FROM iso20022_outbox o JOIN approval_requests r ON r.id=o.approval_id JOIN accounts a ON a.id=r.source_account_id WHERE o.message_id=?",(message_id,)).fetchone()
        if not row: raise HTTPException(404,'Message introuvable')
        if user['role']!='ADMIN' and row['branch_id']!=user.get('branch_id'): raise HTTPException(403,'Accès interdit à cette agence')
        return {'message_id':message_id,'payload_xml':row['payload_xml']}
    return router


def hashlib_sha(value):
    import hashlib
    return hashlib.sha256(value.encode()).hexdigest()
