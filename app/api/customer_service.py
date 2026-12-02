"""Customer support requests, staff assignment, SLA tracking and secure threads."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, model_validator

from app.schemas.requests import StrictRequestModel
from app.database import managed_connection, transaction


SLA_HOURS = {
    "URGENT": (1, 8),
    "HIGH": (4, 24),
    "NORMAL": (8, 72),
    "LOW": (24, 120),
}
TERMINAL_STATUSES = ("REJECTED", "COMPLETED")


class CustomerRequestIn(StrictRequestModel):
    request_type: str = Field(pattern=r"^(CARD|CHEQUE_BOOK|ACCOUNT_CLOSURE|COMPLAINT|OTHER)$")
    subject: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=1500)
    account_id: int | None = Field(default=None, gt=0)


class CustomerRequestReviewIn(StrictRequestModel):
    status: str = Field(pattern=r"^(IN_REVIEW|APPROVED|REJECTED|COMPLETED)$")
    response: str = Field(default="", max_length=1000)


class CustomerRequestMessageIn(StrictRequestModel):
    message: str = Field(min_length=1, max_length=2000)


class CustomerRequestAssignmentChangeIn(StrictRequestModel):
    assigned_to_id: int | None = Field(default=None, gt=0)
    priority: str | None = Field(default=None, pattern=r"^(LOW|NORMAL|HIGH|URGENT)$")
    clear_assignment: bool = False

    @model_validator(mode="after")
    def validate_change(self):
        changes = self.priority is not None or self.assigned_to_id is not None or self.clear_assignment
        if not changes:
            raise ValueError("At least one support assignment or priority change is required")
        if self.clear_assignment and self.assigned_to_id is not None:
            raise ValueError("Cannot assign and clear the assignment in one request")
        return self


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _db_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _parse_db_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _record_event(con, request_id: int, actor_user_id: int | None, event_type: str,
                  from_value: str = "", to_value: str = "") -> None:
    con.execute(
        "INSERT INTO customer_service_request_events(request_id,actor_user_id,event_type,from_value,to_value) "
        "VALUES(?,?,?,?,?)",
        (request_id, actor_user_id, event_type, str(from_value or "")[:120], str(to_value or "")[:120]),
    )


def _staff_scope(user: dict) -> tuple[str, list]:
    if user["role"] == "ADMIN":
        return "", []
    if user["role"] == "MANAGER":
        return " AND r.branch_id=?", [user.get("branch_id")]
    if user["role"] == "TELLER":
        return " AND r.assigned_to=? AND r.branch_id=?", [user["id"], user.get("branch_id")]
    raise HTTPException(403, "Accès réservé au personnel autorisé")


def build_customer_service_router(current_user, require_roles, audit, notify_staff_roles, notify_user):
    router = APIRouter(tags=["Customer service"])

    @router.post("/api/customer/requests", status_code=201)
    def create_request(body: CustomerRequestIn, user=Depends(require_roles("CUSTOMER"))):
        subject = body.subject.strip()
        description = body.description.strip()
        now = _now()
        first_hours, resolution_hours = SLA_HOURS["NORMAL"]
        first_due = _db_time(now + timedelta(hours=first_hours))
        resolution_due = _db_time(now + timedelta(hours=resolution_hours))
        with transaction() as con:
            client = con.execute(
                "SELECT id,branch_id,status FROM clients WHERE id=?", (user["client_id"],)
            ).fetchone()
            if not client or client["status"] != "ACTIVE":
                raise HTTPException(404, "Profil client inactif ou introuvable")
            if body.request_type == "ACCOUNT_CLOSURE" and body.account_id is None:
                raise HTTPException(400, "Sélectionnez le compte à clôturer")
            if body.account_id is not None:
                account = con.execute(
                    "SELECT id,account_number,status FROM accounts WHERE id=? AND client_id=?",
                    (body.account_id, client["id"]),
                ).fetchone()
                if not account or account["status"] == "CLOSED":
                    raise HTTPException(404, "Compte introuvable ou déjà clôturé")
            ref = "SR-" + uuid.uuid4().hex[:12].upper()
            cur = con.execute(
                "INSERT INTO customer_service_requests(reference,client_id,branch_id,submitted_by,request_type,"
                "account_id,subject,description,priority,first_response_due_at,resolution_due_at,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ref, client["id"], client["branch_id"], user["id"], body.request_type,
                 body.account_id, subject, description, "NORMAL", first_due, resolution_due, _db_time(now), _db_time(now)),
            )
            request_id = cur.lastrowid
            _record_event(con, request_id, user["id"], "CREATED", "", "OPEN")
            if description:
                con.execute(
                    "INSERT INTO customer_service_request_messages(request_id,author_user_id,message) VALUES(?,?,?)",
                    (request_id, user["id"], description),
                )
                _record_event(con, request_id, user["id"], "MESSAGE_SENT", "", "CUSTOMER_MESSAGE")
            audit(con, user["id"], "CUSTOMER_REQUEST_CREATED", "SERVICE_REQUEST", request_id, ref)
            notify_staff_roles(con, ("ADMIN",), "CUSTOMER_REQUEST", "Nouvelle demande client",
                               f"{ref} · {subject}", None, "SERVICE_REQUEST", request_id)
            notify_staff_roles(con, ("MANAGER",), "CUSTOMER_REQUEST", "Nouvelle demande client",
                               f"{ref} · {subject}", client["branch_id"], "SERVICE_REQUEST", request_id)
            notify_user(con, user["id"], "CUSTOMER_REQUEST", "Demande enregistrée",
                        f"Votre demande {ref} a été enregistrée.", "SERVICE_REQUEST", request_id)
        return {"id": request_id, "reference": ref, "status": "OPEN", "priority": "NORMAL",
                "first_response_due_at": first_due, "resolution_due_at": resolution_due}

    @router.get("/api/customer/requests")
    def list_requests(
        status: str | None = Query(default=None, max_length=20),
        q: str | None = Query(default=None, max_length=100),
        priority: str | None = Query(default=None, max_length=20),
        assigned_to_me: bool = False,
        limit: int = Query(100, ge=1, le=300),
        offset: int = Query(0, ge=0, le=100000),
        user=Depends(current_user),
    ):
        sql = (
            "SELECT r.*,c.customer_number,c.first_name,c.last_name,u.username AS handler,"
            "a.account_number,assignee.username AS assigned_username "
            "FROM customer_service_requests r JOIN clients c ON c.id=r.client_id "
            "LEFT JOIN users u ON u.id=r.handled_by LEFT JOIN accounts a ON a.id=r.account_id "
            "LEFT JOIN users assignee ON assignee.id=r.assigned_to WHERE 1=1"
        )
        args: list = []
        if user["role"] == "CUSTOMER":
            sql += " AND r.client_id=?"
            args.append(user["client_id"])
        elif user["role"] in ("ADMIN", "MANAGER", "TELLER"):
            scope, scope_args = _staff_scope(user)
            sql += scope
            args.extend(scope_args)
            if assigned_to_me and user["role"] != "ADMIN":
                sql += " AND r.assigned_to=?"
                args.append(user["id"])
        else:
            raise HTTPException(403, "Accès réservé aux clients et au personnel du support")
        if status:
            if status not in ("OPEN", "IN_REVIEW", "APPROVED", "REJECTED", "COMPLETED"):
                raise HTTPException(400, "Filtre de statut invalide")
            sql += " AND r.status=?"
            args.append(status)
        if priority:
            if priority not in SLA_HOURS:
                raise HTTPException(400, "Filtre de priorité invalide")
            sql += " AND r.priority=?"
            args.append(priority)
        if q and q.strip():
            needle = f"%{q.strip()}%"
            sql += " AND (r.reference LIKE ? OR r.subject LIKE ? OR c.customer_number LIKE ? OR c.first_name LIKE ? OR c.last_name LIKE ?)"
            args.extend([needle] * 5)
        count_sql = sql.replace(
            "SELECT r.*,c.customer_number,c.first_name,c.last_name,u.username AS handler,"
            "a.account_number,assignee.username AS assigned_username FROM",
            "SELECT COUNT(*) FROM", 1,
        )
        sql += " ORDER BY CASE r.priority WHEN 'URGENT' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'NORMAL' THEN 2 ELSE 3 END, r.updated_at ASC, r.id DESC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        with managed_connection() as con:
            total = con.execute(count_sql, args[:-2]).fetchone()[0]
            rows = con.execute(sql, args).fetchall()
        now = _now()
        items = []
        for record in rows:
            item = dict(record)
            response_due = _parse_db_time(item.get("first_response_due_at"))
            resolution_due = _parse_db_time(item.get("resolution_due_at"))
            unresolved = item.get("status") not in TERMINAL_STATUSES
            item["first_response_overdue"] = bool(
                unresolved and not item.get("first_response_at") and response_due and response_due < now
            )
            item["resolution_overdue"] = bool(unresolved and resolution_due and resolution_due < now)
            if user["role"] == "CUSTOMER":
                # Assignment identity, internal priority and staff SLA deadlines
                # are operational metadata and are not disclosed to customers.
                for private_key in ("assigned_to", "assigned_username", "assigned_at", "first_response_due_at",
                                    "resolution_due_at", "first_response_at", "resolved_at", "handler",
                                    "first_response_overdue", "resolution_overdue", "priority"):
                    item.pop(private_key, None)
            items.append(item)
        return {"items": items, "total": int(total), "limit": limit, "offset": offset,
                "has_more": offset + len(items) < int(total)}

    @router.get("/api/customer/support/agents")
    def support_agents(user=Depends(require_roles("ADMIN", "MANAGER"))):
        with managed_connection() as con:
            if user["role"] == "ADMIN":
                rows = con.execute(
                    "SELECT id,username,role,branch_id FROM users WHERE active=1 AND role IN ('MANAGER','TELLER') ORDER BY role,username"
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT id,username,role,branch_id FROM users WHERE active=1 AND role IN ('MANAGER','TELLER') AND branch_id=? ORDER BY role,username",
                    (user.get("branch_id"),),
                ).fetchall()
        return {"items": [dict(row) for row in rows]}

    @router.get("/api/customer/support/summary")
    def support_summary(user=Depends(require_roles("ADMIN", "MANAGER", "TELLER"))):
        scope, scope_args = _staff_scope(user)
        base = (
            "SELECT r.status,r.priority,r.assigned_to,r.first_response_due_at,r.first_response_at,"
            "r.resolution_due_at FROM customer_service_requests r WHERE 1=1" + scope
        )
        with managed_connection() as con:
            rows = con.execute(base, scope_args).fetchall()
        result = {
            "total": len(rows), "open": 0, "in_review": 0, "approved": 0, "unassigned": 0,
            "assigned_to_me": 0, "first_response_overdue": 0, "resolution_overdue": 0,
            "urgent": 0, "high": 0,
        }
        now = _now()
        for row in rows:
            status = str(row["status"]).lower()
            if status in result:
                result[status] += 1
            if row["status"] not in TERMINAL_STATUSES:
                if row["assigned_to"] is None:
                    result["unassigned"] += 1
                if row["assigned_to"] == user["id"]:
                    result["assigned_to_me"] += 1
                first_due = _parse_db_time(row["first_response_due_at"])
                resolution_due = _parse_db_time(row["resolution_due_at"])
                if not row["first_response_at"] and first_due and first_due < now:
                    result["first_response_overdue"] += 1
                if resolution_due and resolution_due < now:
                    result["resolution_overdue"] += 1
            if row["priority"] == "URGENT" and row["status"] not in TERMINAL_STATUSES:
                result["urgent"] += 1
            elif row["priority"] == "HIGH" and row["status"] not in TERMINAL_STATUSES:
                result["high"] += 1
        return result

    @router.get("/api/customer/support/performance")
    def support_performance(
        days: int = Query(default=30, ge=7, le=90),
        branch_id: int | None = Query(default=None, gt=0),
        user=Depends(require_roles("ADMIN", "MANAGER")),
    ):
        """Return scoped, privacy-safe branch and agent service metrics.

        Only aggregate support workload/SLA measures are returned; no customer
        identifiers, subjects, descriptions, or message content leave this API.
        MANAGER is always pinned to their own branch, even when a caller passes
        another branch identifier.
        """
        selected_branch = branch_id
        if user["role"] == "MANAGER":
            own_branch = user.get("branch_id")
            if own_branch is None or (branch_id is not None and branch_id != own_branch):
                raise HTTPException(404, "Agence introuvable")
            selected_branch = own_branch

        cutoff = _db_time(_now() - timedelta(days=days))
        now = _now()
        with managed_connection() as con:
            branch_sql = "SELECT id,code,name,active FROM branches"
            branch_args: list = []
            if selected_branch is not None:
                branch_sql += " WHERE id=?"
                branch_args.append(selected_branch)
            branch_sql += " ORDER BY code,id"
            branch_rows = con.execute(branch_sql, branch_args).fetchall()
            available_branch_rows = (
                con.execute("SELECT id,code,name,active FROM branches ORDER BY code,id").fetchall()
                if user["role"] == "ADMIN" else branch_rows
            )
            if selected_branch is not None and not branch_rows:
                raise HTTPException(404, "Agence introuvable")

            branch_ids = [int(row["id"]) for row in branch_rows]
            if not branch_ids:
                return {"period_days": days, "branches": [], "totals": {}, "branch_summary": [], "agents": []}
            placeholders = ",".join("?" for _ in branch_ids)
            request_rows = con.execute(
                "SELECT id,branch_id,assigned_to,status,priority,created_at,first_response_at,"
                "first_response_due_at,resolved_at,resolution_due_at "
                f"FROM customer_service_requests WHERE branch_id IN ({placeholders}) AND created_at>=?",
                [*branch_ids, cutoff],
            ).fetchall()
            agent_rows = con.execute(
                "SELECT id,username,role,branch_id,active FROM users "
                f"WHERE role IN ('MANAGER','TELLER') AND branch_id IN ({placeholders}) ORDER BY branch_id,role,username,id",
                branch_ids,
            ).fetchall()
            event_rows = con.execute(
                "SELECT e.request_id,e.event_type,e.actor_user_id FROM customer_service_request_events e "
                "JOIN customer_service_requests r ON r.id=e.request_id "
                f"WHERE r.branch_id IN ({placeholders}) AND r.created_at>=? "
                "AND e.event_type IN ('FIRST_RESPONSE','RESOLVED') ORDER BY e.id ASC",
                [*branch_ids, cutoff],
            ).fetchall()

        def fresh_bucket() -> dict:
            return {
                "total": 0, "open": 0, "in_review": 0, "approved": 0,
                "rejected": 0, "completed": 0, "assigned_open": 0,
                "unassigned_open": 0, "urgent_open": 0,
                "first_response_on_time": 0, "first_response_late": 0,
                "first_response_overdue": 0, "resolution_on_time": 0,
                "resolution_late": 0, "resolution_overdue": 0,
                "_first_response_minutes": [], "_resolution_minutes": [],
            }

        def add_request(bucket: dict, record, *, include_sla_metrics: bool = True) -> None:
            bucket["total"] += 1
            status_value = str(record["status"] or "").upper()
            if status_value in ("OPEN", "IN_REVIEW", "APPROVED"):
                bucket["open"] += 1
                if record["assigned_to"] is None:
                    bucket["unassigned_open"] += 1
                else:
                    bucket["assigned_open"] += 1
                if record["priority"] == "URGENT":
                    bucket["urgent_open"] += 1
            elif status_value.lower() in bucket:
                bucket[status_value.lower()] += 1

            if include_sla_metrics:
                created_at = _parse_db_time(record["created_at"])
                response_at = _parse_db_time(record["first_response_at"])
                response_due = _parse_db_time(record["first_response_due_at"])
                resolved_at = _parse_db_time(record["resolved_at"])
                resolution_due = _parse_db_time(record["resolution_due_at"])
                active_request = status_value not in TERMINAL_STATUSES
                if created_at and response_at:
                    elapsed = (response_at - created_at).total_seconds() / 60
                    if elapsed >= 0:
                        bucket["_first_response_minutes"].append(elapsed)
                    if response_due:
                        if response_at <= response_due:
                            bucket["first_response_on_time"] += 1
                        else:
                            bucket["first_response_late"] += 1
                elif active_request and response_due and response_due < now:
                    bucket["first_response_overdue"] += 1

                if created_at and resolved_at:
                    elapsed = (resolved_at - created_at).total_seconds() / 60
                    if elapsed >= 0:
                        bucket["_resolution_minutes"].append(elapsed)
                    if resolution_due:
                        if resolved_at <= resolution_due:
                            bucket["resolution_on_time"] += 1
                        else:
                            bucket["resolution_late"] += 1
                elif active_request and resolution_due and resolution_due < now:
                    bucket["resolution_overdue"] += 1

        def merge_bucket(target: dict, source: dict) -> None:
            for key, value in source.items():
                if key.startswith("_"):
                    target[key].extend(value)
                elif isinstance(value, (int, float)):
                    target[key] += value

        def finalize_bucket(bucket: dict) -> dict:
            first_values = bucket.pop("_first_response_minutes")
            resolution_values = bucket.pop("_resolution_minutes")
            first_count = bucket["first_response_on_time"] + bucket["first_response_late"]
            resolution_count = bucket["resolution_on_time"] + bucket["resolution_late"]
            bucket["avg_first_response_minutes"] = round(sum(first_values) / len(first_values), 1) if first_values else None
            bucket["avg_resolution_minutes"] = round(sum(resolution_values) / len(resolution_values), 1) if resolution_values else None
            bucket["first_response_sla_percent"] = round(bucket["first_response_on_time"] * 100 / first_count, 1) if first_count else None
            bucket["resolution_sla_percent"] = round(bucket["resolution_on_time"] * 100 / resolution_count, 1) if resolution_count else None
            return bucket

        branch_map = {int(row["id"]): dict(row) for row in branch_rows}
        branch_buckets = {branch_key: fresh_bucket() for branch_key in branch_map}
        agent_map = {int(row["id"]): dict(row) for row in agent_rows}
        agent_buckets = {agent_key: fresh_bucket() for agent_key in agent_map}
        request_by_id = {}
        for row in request_rows:
            branch_key = int(row["branch_id"]) if row["branch_id"] is not None else None
            if branch_key not in branch_buckets:
                continue
            request_by_id[int(row["id"])] = row
            add_request(branch_buckets[branch_key], row)
            assignee = row["assigned_to"]
            if assignee is not None and int(assignee) in agent_buckets:
                # Workload follows the current assignee. SLA response and
                # resolution credit is attributed separately to the actor
                # recorded in the immutable event timeline below.
                add_request(agent_buckets[int(assignee)], row, include_sla_metrics=False)
                if row["status"] not in TERMINAL_STATUSES:
                    first_due = _parse_db_time(row["first_response_due_at"])
                    resolution_due = _parse_db_time(row["resolution_due_at"])
                    if not row["first_response_at"] and first_due and first_due < now:
                        agent_buckets[int(assignee)]["first_response_overdue"] += 1
                    if not row["resolved_at"] and resolution_due and resolution_due < now:
                        agent_buckets[int(assignee)]["resolution_overdue"] += 1

        event_actor = {}
        for event in event_rows:
            event_key = (int(event["request_id"]), str(event["event_type"]))
            if event["actor_user_id"] is not None:
                event_actor.setdefault(event_key, int(event["actor_user_id"]))
        for request_id, record in request_by_id.items():
            created_at = _parse_db_time(record["created_at"])
            response_at = _parse_db_time(record["first_response_at"])
            response_due = _parse_db_time(record["first_response_due_at"])
            if response_at and response_due and created_at:
                responder = event_actor.get((request_id, "FIRST_RESPONSE"))
                if responder in agent_buckets:
                    bucket = agent_buckets[responder]
                    elapsed = (response_at - created_at).total_seconds() / 60
                    if elapsed >= 0:
                        bucket["_first_response_minutes"].append(elapsed)
                    if response_at <= response_due:
                        bucket["first_response_on_time"] += 1
                    else:
                        bucket["first_response_late"] += 1

            resolved_at = _parse_db_time(record["resolved_at"])
            resolution_due = _parse_db_time(record["resolution_due_at"])
            if resolved_at and resolution_due and created_at:
                resolver = event_actor.get((request_id, "RESOLVED"))
                if resolver in agent_buckets:
                    bucket = agent_buckets[resolver]
                    elapsed = (resolved_at - created_at).total_seconds() / 60
                    if elapsed >= 0:
                        bucket["_resolution_minutes"].append(elapsed)
                    if resolved_at <= resolution_due:
                        bucket["resolution_on_time"] += 1
                    else:
                        bucket["resolution_late"] += 1

        branch_summary = []
        totals = fresh_bucket()
        for branch_key, bucket in branch_buckets.items():
            merge_bucket(totals, bucket)
            branch_info = branch_map[branch_key]
            branch_summary.append({
                "branch_id": branch_key,
                "branch_code": branch_info["code"],
                "branch_name": branch_info["name"],
                "active": bool(branch_info["active"]),
                **finalize_bucket(bucket),
            })

        agents = []
        for agent_key, bucket in agent_buckets.items():
            agent_info = agent_map[agent_key]
            branch_info = branch_map.get(int(agent_info["branch_id"]))
            agents.append({
                "user_id": agent_key,
                "username": agent_info["username"],
                "role": agent_info["role"],
                "active": bool(agent_info["active"]),
                "branch_id": agent_info["branch_id"],
                "branch_code": branch_info["code"] if branch_info else None,
                "branch_name": branch_info["name"] if branch_info else None,
                **finalize_bucket(bucket),
            })
        agents.sort(key=lambda item: (not item["active"], item["branch_code"] or "", item["role"], item["username"]))
        return {
            "period_days": days,
            "from": cutoff,
            "to": _db_time(now),
            "branches": [{"id": int(item["id"]), "code": item["code"], "name": item["name"], "active": bool(item["active"])}
                         for item in available_branch_rows],
            "totals": finalize_bucket(totals),
            "branch_summary": branch_summary,
            "agents": agents,
        }

    @router.post("/api/customer/requests/{request_id}/auto-assign")
    def auto_assign_request(request_id: int, user=Depends(require_roles("ADMIN", "MANAGER"))):
        """Assign one unassigned request to the least-loaded active teller in its branch."""
        with transaction() as con:
            row = con.execute(
                "SELECT id,reference,branch_id,status,assigned_to FROM customer_service_requests WHERE id=?",
                (request_id,),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Demande introuvable")
            if user["role"] == "MANAGER" and row["branch_id"] != user.get("branch_id"):
                raise HTTPException(404, "Demande introuvable")
            if row["status"] in TERMINAL_STATUSES:
                raise HTTPException(409, "Une demande clôturée ne peut pas être attribuée")
            if row["assigned_to"] is not None:
                raise HTTPException(409, "Cette demande est déjà attribuée")
            if row["branch_id"] is None:
                raise HTTPException(409, "La demande n'est rattachée à aucune agence")

            candidate = con.execute(
                "SELECT u.id,u.username,COUNT(r.id) AS open_load "
                "FROM users u LEFT JOIN customer_service_requests r "
                "ON r.assigned_to=u.id AND r.branch_id=u.branch_id AND r.status NOT IN ('REJECTED','COMPLETED') "
                "WHERE u.active=1 AND u.role='TELLER' AND u.branch_id=? "
                "GROUP BY u.id,u.username ORDER BY open_load ASC,u.id ASC LIMIT 1",
                (row["branch_id"],),
            ).fetchone()
            if not candidate:
                raise HTTPException(409, "Aucun caissier actif n'est disponible dans cette agence")

            assigned_at = _db_time(_now())
            updated = con.execute(
                "UPDATE customer_service_requests SET assigned_to=?,assigned_at=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND assigned_to IS NULL AND status NOT IN ('REJECTED','COMPLETED')",
                (candidate["id"], assigned_at, request_id),
            )
            if getattr(updated, "rowcount", 0) != 1:
                raise HTTPException(409, "La demande a été modifiée simultanément; actualisez la liste")
            _record_event(con, request_id, user["id"], "ASSIGNED", "", candidate["id"])
            audit(con, user["id"], "CUSTOMER_REQUEST_AUTO_ASSIGNED", "SERVICE_REQUEST", request_id,
                  f"assigned_to={candidate['id']}")
            notify_user(con, candidate["id"], "CUSTOMER_REQUEST_ASSIGNED", "Nouvelle demande attribuée",
                        f"La demande {row['reference']} vous a été attribuée. Connectez-vous pour la consulter.",
                        "SERVICE_REQUEST", request_id)
        return {"id": request_id, "assigned_to_id": candidate["id"],
                "assigned_username": candidate["username"], "assigned_at": assigned_at,
                "strategy": "LEAST_OPEN_REQUESTS"}

    @router.patch("/api/customer/requests/{request_id}/assignment")
    def update_assignment(request_id: int, body: CustomerRequestAssignmentChangeIn,
                          user=Depends(require_roles("ADMIN", "MANAGER"))):
        with transaction() as con:
            row = con.execute("SELECT * FROM customer_service_requests WHERE id=?", (request_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Demande introuvable")
            if user["role"] != "ADMIN" and row["branch_id"] != user.get("branch_id"):
                raise HTTPException(404, "Demande introuvable")
            if row["status"] in TERMINAL_STATUSES:
                raise HTTPException(409, "Une demande clôturée ne peut plus être réaffectée")

            assigned_to = row["assigned_to"]
            assigned_at = row["assigned_at"]
            if body.clear_assignment:
                assigned_to = None
                assigned_at = None
            elif body.assigned_to_id is not None:
                agent = con.execute(
                    "SELECT id,role,branch_id,active FROM users WHERE id=?", (body.assigned_to_id,)
                ).fetchone()
                if not agent or not agent["active"] or agent["role"] not in ("MANAGER", "TELLER"):
                    raise HTTPException(422, "Le collaborateur sélectionné n'est pas un agent de support actif")
                if user["role"] == "MANAGER" and agent["branch_id"] != user.get("branch_id"):
                    raise HTTPException(404, "Collaborateur introuvable dans cette agence")
                if agent["role"] == "TELLER" and agent["branch_id"] != row["branch_id"]:
                    raise HTTPException(422, "Le caissier doit appartenir à l'agence de la demande")
                assigned_to = agent["id"]
                assigned_at = _db_time(_now())

            priority = body.priority or row["priority"]
            first_response_due = row["first_response_due_at"]
            resolution_due = row["resolution_due_at"]
            if priority not in SLA_HOURS:
                raise HTTPException(422, "Priorité invalide")
            if priority != row["priority"]:
                created = _parse_db_time(row["created_at"]) or _now()
                first_hours, resolution_hours = SLA_HOURS[priority]
                first_due = _db_time(created + timedelta(hours=first_hours))
                resolution_due = _db_time(created + timedelta(hours=resolution_hours))
                first_response_due = first_due
                con.execute(
                    "UPDATE customer_service_requests SET priority=?,first_response_due_at=?,resolution_due_at=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (priority, first_due, resolution_due, request_id),
                )
                _record_event(con, request_id, user["id"], "PRIORITY_CHANGED", row["priority"], priority)
                audit(con, user["id"], "CUSTOMER_REQUEST_PRIORITY_CHANGED", "SERVICE_REQUEST", request_id,
                      f"{row['priority']}->{priority}")

            if assigned_to != row["assigned_to"]:
                con.execute(
                    "UPDATE customer_service_requests SET assigned_to=?,assigned_at=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (assigned_to, assigned_at, request_id),
                )
                event_type = "ASSIGNED" if assigned_to is not None else "UNASSIGNED"
                _record_event(con, request_id, user["id"], event_type,
                              row["assigned_to"] or "", assigned_to or "")
                audit(con, user["id"], "CUSTOMER_REQUEST_ASSIGNED" if assigned_to else "CUSTOMER_REQUEST_UNASSIGNED",
                      "SERVICE_REQUEST", request_id, str(assigned_to or ""))
                if assigned_to is not None:
                    notify_user(con, assigned_to, "CUSTOMER_REQUEST_ASSIGNED", "Nouvelle demande attribuée",
                                f"La demande {row['reference']} vous a été attribuée. Connectez-vous pour la consulter.",
                                "SERVICE_REQUEST", request_id)
            if body.clear_assignment or body.assigned_to_id is not None or body.priority is not None:
                con.execute("UPDATE customer_service_requests SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (request_id,))
        return {"id": request_id, "assigned_to_id": assigned_to, "priority": priority,
                "first_response_due_at": first_response_due, "resolution_due_at": resolution_due}

    @router.patch("/api/customer/requests/{request_id}")
    def review_request(request_id: int, body: CustomerRequestReviewIn,
                       user=Depends(require_roles("ADMIN", "MANAGER"))):
        with transaction() as con:
            row = con.execute("SELECT * FROM customer_service_requests WHERE id=?", (request_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Demande introuvable")
            if user["role"] != "ADMIN" and row["branch_id"] != user.get("branch_id"):
                raise HTTPException(404, "Demande introuvable")
            transitions = {
                "OPEN": {"IN_REVIEW", "APPROVED", "REJECTED"},
                "IN_REVIEW": {"APPROVED", "REJECTED", "COMPLETED"},
                "APPROVED": {"COMPLETED"},
                "REJECTED": set(), "COMPLETED": set(),
            }
            if body.status not in transitions.get(row["status"], set()):
                raise HTTPException(409, f"Transition de demande interdite: {row['status']} vers {body.status}")
            if body.status == "COMPLETED" and row["request_type"] == "ACCOUNT_CLOSURE":
                if not row["account_id"]:
                    raise HTTPException(409, "Demande de clôture sans compte associé")
                account = con.execute(
                    "SELECT id,status,balance_cents FROM accounts WHERE id=? AND client_id=?",
                    (row["account_id"], row["client_id"]),
                ).fetchone()
                if not account or account["status"] == "CLOSED":
                    raise HTTPException(409, "Le compte est introuvable ou déjà clôturé")
                if int(account["balance_cents"]) != 0:
                    raise HTTPException(409, "Le compte doit avoir un solde nul avant sa clôture")
                pending = con.execute(
                    "SELECT COUNT(*) FROM approval_requests WHERE status='PENDING' AND (source_account_id=? OR destination_account_id=?)",
                    (row["account_id"], row["account_id"]),
                ).fetchone()[0]
                if pending:
                    raise HTTPException(409, "Le compte possède des virements en attente")
                con.execute("UPDATE accounts SET status='CLOSED',version=version+1 WHERE id=? AND status!='CLOSED'",
                            (row["account_id"],))
                audit(con, user["id"], "ACCOUNT_CLOSED_AFTER_REQUEST", "ACCOUNT", row["account_id"], row["reference"])
            now = _db_time(_now())
            resolved_at = now if body.status in TERMINAL_STATUSES else None
            con.execute(
                "UPDATE customer_service_requests SET status=?,handled_by=?,response=?,updated_at=CURRENT_TIMESTAMP,"
                "first_response_at=CASE WHEN ?<>'' THEN COALESCE(first_response_at,?) ELSE first_response_at END,"
                "resolved_at=COALESCE(?,resolved_at) WHERE id=?",
                (body.status, user["id"], body.response.strip(), body.response.strip(), now, resolved_at, request_id),
            )
            _record_event(con, request_id, user["id"], "STATUS_CHANGED", row["status"], body.status)
            if body.response.strip() and not row["first_response_at"]:
                _record_event(con, request_id, user["id"], "FIRST_RESPONSE", "", "STAFF_RESPONSE")
            if resolved_at:
                _record_event(con, request_id, user["id"], "RESOLVED", "", body.status)
            if body.response.strip():
                con.execute(
                    "INSERT INTO customer_service_request_messages(request_id,author_user_id,message) VALUES(?,?,?)",
                    (request_id, user["id"], body.response.strip()),
                )
                _record_event(con, request_id, user["id"], "MESSAGE_SENT", "", "STAFF_MESSAGE")
            audit(con, user["id"], "CUSTOMER_REQUEST_REVIEWED", "SERVICE_REQUEST", request_id, body.status)
            client_users = con.execute("SELECT id FROM users WHERE client_id=? AND active=1", (row["client_id"],)).fetchall()
            for target in client_users:
                notify_user(con, target["id"], "CUSTOMER_REQUEST", "Mise à jour de votre demande",
                            f"Votre demande {row['reference']} est maintenant {body.status}. {body.response.strip()}",
                            "SERVICE_REQUEST", request_id)
        return {"id": request_id, "status": body.status}

    def _authorized_request(con, request_id: int, user: dict):
        row = con.execute("SELECT * FROM customer_service_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Demande introuvable")
        if user["role"] == "CUSTOMER":
            if row["client_id"] != user.get("client_id"):
                raise HTTPException(404, "Demande introuvable")
        elif user["role"] == "MANAGER":
            if row["branch_id"] != user.get("branch_id"):
                raise HTTPException(404, "Demande introuvable")
        elif user["role"] == "TELLER":
            if row["assigned_to"] != user["id"] or row["branch_id"] != user.get("branch_id"):
                raise HTTPException(404, "Demande introuvable")
        elif user["role"] != "ADMIN":
            raise HTTPException(403, "Accès réservé au client concerné et à son équipe de support")
        return row

    @router.get("/api/customer/requests/{request_id}/messages")
    def list_request_messages(request_id: int, user=Depends(current_user)):
        with managed_connection() as con:
            _authorized_request(con, request_id, user)
            rows = con.execute(
                "SELECT m.id,m.request_id,m.author_user_id,m.message,m.created_at,u.username,u.role "
                "FROM customer_service_request_messages m JOIN users u ON u.id=m.author_user_id "
                "WHERE m.request_id=? ORDER BY m.id ASC LIMIT 200", (request_id,),
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    @router.get("/api/customer/requests/{request_id}/timeline")
    def request_timeline(request_id: int, user=Depends(current_user)):
        with managed_connection() as con:
            row = _authorized_request(con, request_id, user)
            rows = con.execute(
                "SELECT e.id,e.event_type,e.from_value,e.to_value,e.created_at,u.username,u.role "
                "FROM customer_service_request_events e LEFT JOIN users u ON u.id=e.actor_user_id "
                "WHERE e.request_id=? ORDER BY e.id ASC LIMIT 300", (request_id,),
            ).fetchall()
        items = [dict(item) for item in rows]
        if user["role"] == "CUSTOMER":
            items = [item for item in items if item["event_type"] in ("CREATED", "STATUS_CHANGED", "MESSAGE_SENT", "RESOLVED")]
        return {"items": items}

    @router.post("/api/customer/requests/{request_id}/messages", status_code=201)
    def add_request_message(request_id: int, body: CustomerRequestMessageIn, user=Depends(current_user)):
        message = body.message.strip()
        if not message:
            raise HTTPException(422, "Le message ne peut pas être vide")
        with transaction() as con:
            row = _authorized_request(con, request_id, user)
            if row["status"] in TERMINAL_STATUSES:
                raise HTTPException(409, "Cette conversation est clôturée")
            result = con.execute(
                "INSERT INTO customer_service_request_messages(request_id,author_user_id,message) VALUES(?,?,?) RETURNING id",
                (request_id, user["id"], message),
            ).fetchone()
            now = _db_time(_now())
            if user["role"] != "CUSTOMER" and not row["first_response_at"]:
                con.execute(
                    "UPDATE customer_service_requests SET updated_at=CURRENT_TIMESTAMP,first_response_at=? WHERE id=?",
                    (now, request_id),
                )
                _record_event(con, request_id, user["id"], "FIRST_RESPONSE", "", "STAFF_RESPONSE")
            else:
                con.execute("UPDATE customer_service_requests SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (request_id,))
            _record_event(con, request_id, user["id"], "MESSAGE_SENT", "",
                          "CUSTOMER_MESSAGE" if user["role"] == "CUSTOMER" else "STAFF_MESSAGE")
            audit(con, user["id"], "CUSTOMER_REQUEST_MESSAGE_ADDED", "SERVICE_REQUEST", request_id,
                  "CUSTOMER_MESSAGE" if user["role"] == "CUSTOMER" else "STAFF_MESSAGE")
            if user["role"] == "CUSTOMER":
                notify_staff_roles(con, ("ADMIN",), "CUSTOMER_REQUEST_MESSAGE", "Nouveau message client",
                                   f"{row['reference']} · Nouveau message sécurisé", None, "SERVICE_REQUEST", request_id)
                notify_staff_roles(con, ("MANAGER",), "CUSTOMER_REQUEST_MESSAGE", "Nouveau message client",
                                   f"{row['reference']} · Nouveau message sécurisé", row["branch_id"], "SERVICE_REQUEST", request_id)
                if row["assigned_to"]:
                    notify_user(con, row["assigned_to"], "CUSTOMER_REQUEST_MESSAGE", "Nouveau message client",
                                "Un client a répondu à votre demande attribuée.", "SERVICE_REQUEST", request_id)
            else:
                targets = con.execute("SELECT id FROM users WHERE client_id=? AND active=1", (row["client_id"],)).fetchall()
                for target in targets:
                    notify_user(con, target["id"], "CUSTOMER_REQUEST_MESSAGE", "Nouvelle réponse de votre agence",
                                "Votre équipe bancaire a ajouté une réponse sécurisée. Connectez-vous pour la consulter.",
                                "SERVICE_REQUEST", request_id)
        return {"id": result["id"], "request_id": request_id, "created": True}

    return router
