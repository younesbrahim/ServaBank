"""SEREVA Advantage: verified income, merchants, immutable offers and financing schedules."""
import re

VERSION = 14
DESCRIPTION = "SEREVA Advantage merchant offers, verified eligibility, applications and installment contracts"


def upgrade(connection, backend: str = "sqlite") -> None:
    if backend not in ("sqlite", "postgresql"):
        raise ValueError(f"Unsupported database backend: {backend}")
    statements = [
        """CREATE TABLE IF NOT EXISTS customer_financial_profiles (
            client_id INTEGER PRIMARY KEY REFERENCES clients(id),
            monthly_net_income_cents INTEGER NOT NULL CHECK(monthly_net_income_cents >= 0),
            monthly_obligations_cents INTEGER NOT NULL DEFAULT 0 CHECK(monthly_obligations_cents >= 0),
            evidence_reference TEXT NOT NULL CHECK(length(evidence_reference) BETWEEN 3 AND 120),
            verified_by INTEGER NOT NULL REFERENCES users(id),
            verified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            review_note TEXT NOT NULL DEFAULT ''
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_merchants (
            id INTEGER PRIMARY KEY,
            merchant_code TEXT NOT NULL UNIQUE,
            legal_name TEXT NOT NULL,
            registration_reference TEXT NOT NULL,
            settlement_account_id INTEGER NOT NULL REFERENCES accounts(id),
            status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING','ACTIVE','SUSPENDED','CLOSED')),
            created_by INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            verified_by INTEGER REFERENCES users(id), verified_at TEXT,
            settlement_account_evidence_reference TEXT NOT NULL DEFAULT ''
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_offers (
            id INTEGER PRIMARY KEY,
            offer_code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            merchant_id INTEGER NOT NULL REFERENCES advantage_merchants(id),
            product_name TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'DZD' CHECK(currency='DZD'),
            cash_price_cents INTEGER NOT NULL CHECK(cash_price_cents > 0),
            promotional_price_cents INTEGER NOT NULL CHECK(promotional_price_cents > 0 AND promotional_price_cents <= cash_price_cents),
            down_payment_cents INTEGER NOT NULL DEFAULT 0 CHECK(down_payment_cents >= 0),
            total_repayment_cents INTEGER NOT NULL CHECK(total_repayment_cents > 0),
            installment_count INTEGER NOT NULL CHECK(installment_count BETWEEN 1 AND 120),
            first_due_days INTEGER NOT NULL DEFAULT 30 CHECK(first_due_days BETWEEN 1 AND 90),
            minimum_tenure_months INTEGER NOT NULL DEFAULT 0 CHECK(minimum_tenure_months BETWEEN 0 AND 600),
            minimum_income_cents INTEGER NOT NULL DEFAULT 0 CHECK(minimum_income_cents >= 0),
            maximum_debt_ratio_bps INTEGER NOT NULL DEFAULT 3500 CHECK(maximum_debt_ratio_bps BETWEEN 100 AND 8000),
            status TEXT NOT NULL DEFAULT 'DRAFT' CHECK(status IN ('DRAFT','PUBLISHED','PAUSED','CLOSED')),
            published_at TEXT, expires_at TEXT,
            created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_applications (
            id INTEGER PRIMARY KEY,
            reference TEXT NOT NULL UNIQUE,
            offer_id INTEGER NOT NULL REFERENCES advantage_offers(id),
            client_id INTEGER NOT NULL REFERENCES clients(id),
            status TEXT NOT NULL DEFAULT 'SUBMITTED' CHECK(status IN ('SUBMITTED','IN_REVIEW','APPROVED','REJECTED','ACCEPTED','CANCELLED')),
            eligibility_snapshot TEXT NOT NULL,
            reviewed_by INTEGER REFERENCES users(id), review_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reviewed_at TEXT, accepted_at TEXT,
            UNIQUE(offer_id, client_id)
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_contracts (
            id INTEGER PRIMARY KEY,
            contract_number TEXT NOT NULL UNIQUE,
            application_id INTEGER NOT NULL UNIQUE REFERENCES advantage_applications(id),
            client_id INTEGER NOT NULL REFERENCES clients(id), merchant_id INTEGER NOT NULL REFERENCES advantage_merchants(id),
            currency TEXT NOT NULL DEFAULT 'DZD' CHECK(currency='DZD'),
            cash_price_cents INTEGER NOT NULL, promotional_price_cents INTEGER NOT NULL,
            down_payment_cents INTEGER NOT NULL, principal_cents INTEGER NOT NULL,
            total_repayment_cents INTEGER NOT NULL, installment_count INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('PENDING_DOWN_PAYMENT','ACTIVE','PAID','DEFAULTED','CANCELLED')),
            accepted_at TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_installments (
            id INTEGER PRIMARY KEY,
            contract_id INTEGER NOT NULL REFERENCES advantage_contracts(id),
            installment_number INTEGER NOT NULL,
            due_at TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            paid_cents INTEGER NOT NULL DEFAULT 0 CHECK(paid_cents >= 0 AND paid_cents <= amount_cents),
            status TEXT NOT NULL DEFAULT 'DUE' CHECK(status IN ('DUE','PARTIAL','PAID','OVERDUE')),
            UNIQUE(contract_id, installment_number)
        )""",
        """CREATE TABLE IF NOT EXISTS advantage_events (
            id INTEGER PRIMARY KEY,
            entity_type TEXT NOT NULL CHECK(entity_type IN ('MERCHANT','OFFER','APPLICATION','CONTRACT','INSTALLMENT','CLIENT')),
            entity_id INTEGER NOT NULL, actor_user_id INTEGER REFERENCES users(id),
            event_type TEXT NOT NULL, details TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS idx_advantage_offers_status_expiry ON advantage_offers(status,expires_at,id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_advantage_apps_client_status ON advantage_applications(client_id,status,id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_advantage_apps_offer_status ON advantage_applications(offer_id,status,id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_advantage_installments_due ON advantage_installments(status,due_at,contract_id)",
        "CREATE INDEX IF NOT EXISTS idx_advantage_contracts_client ON advantage_contracts(client_id,status,id DESC)",
    ]
    if backend == "postgresql":
        statements = [s.replace("id INTEGER PRIMARY KEY", "id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY") for s in statements]
        statements = [re.sub(r"\bINTEGER\b", "BIGINT", s, flags=re.I) for s in statements]
        statements = [re.sub(r"(TEXT(?:\s+NOT NULL)?\s+DEFAULT)\s+CURRENT_TIMESTAMP\b", r"\1 (CURRENT_TIMESTAMP::text)", s, flags=re.I) for s in statements]
    for statement in statements:
        connection.execute(statement)
    if backend == "sqlite":
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_events_no_update BEFORE UPDATE ON advantage_events BEGIN SELECT RAISE(ABORT,'Advantage events are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_events_no_delete BEFORE DELETE ON advantage_events BEGIN SELECT RAISE(ABORT,'Advantage events are append-only'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_published_offer_terms_immutable BEFORE UPDATE OF offer_code,title,description,merchant_id,product_name,currency,cash_price_cents,promotional_price_cents,down_payment_cents,total_repayment_cents,installment_count,first_due_days,minimum_tenure_months,minimum_income_cents,maximum_debt_ratio_bps,expires_at ON advantage_offers WHEN OLD.status IN ('PUBLISHED','PAUSED','CLOSED') BEGIN SELECT RAISE(ABORT,'Published offer terms are immutable; create a new offer'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_contract_terms_immutable BEFORE UPDATE OF contract_number,application_id,client_id,merchant_id,currency,cash_price_cents,promotional_price_cents,down_payment_cents,principal_cents,total_repayment_cents,installment_count,accepted_at ON advantage_contracts BEGIN SELECT RAISE(ABORT,'Financing contract terms are immutable'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS trg_advantage_installment_terms_immutable BEFORE UPDATE OF contract_id,installment_number,due_at,amount_cents ON advantage_installments BEGIN SELECT RAISE(ABORT,'Installment terms are immutable'); END""")
    else:
        connection.execute("""CREATE OR REPLACE FUNCTION reject_advantage_event_mutation() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'Advantage events are append-only'; END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_advantage_events_no_mutation ON advantage_events")
        connection.execute("""CREATE TRIGGER trg_advantage_events_no_mutation BEFORE UPDATE OR DELETE ON advantage_events FOR EACH ROW EXECUTE FUNCTION reject_advantage_event_mutation()""")
        connection.execute("""CREATE OR REPLACE FUNCTION reject_published_advantage_offer_terms() RETURNS trigger AS $$ BEGIN IF OLD.status IN ('PUBLISHED','PAUSED','CLOSED') AND (NEW.offer_code,NEW.title,NEW.description,NEW.merchant_id,NEW.product_name,NEW.currency,NEW.cash_price_cents,NEW.promotional_price_cents,NEW.down_payment_cents,NEW.total_repayment_cents,NEW.installment_count,NEW.first_due_days,NEW.minimum_tenure_months,NEW.minimum_income_cents,NEW.maximum_debt_ratio_bps,NEW.expires_at) IS DISTINCT FROM (OLD.offer_code,OLD.title,OLD.description,OLD.merchant_id,OLD.product_name,OLD.currency,OLD.cash_price_cents,OLD.promotional_price_cents,OLD.down_payment_cents,OLD.total_repayment_cents,OLD.installment_count,OLD.first_due_days,OLD.minimum_tenure_months,OLD.minimum_income_cents,OLD.maximum_debt_ratio_bps,OLD.expires_at) THEN RAISE EXCEPTION 'Published offer terms are immutable; create a new offer'; END IF; RETURN NEW; END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_advantage_published_offer_terms_immutable ON advantage_offers")
        connection.execute("""CREATE TRIGGER trg_advantage_published_offer_terms_immutable BEFORE UPDATE ON advantage_offers FOR EACH ROW EXECUTE FUNCTION reject_published_advantage_offer_terms()""")
        connection.execute("""CREATE OR REPLACE FUNCTION reject_advantage_contract_term_mutation() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'Financing contract terms are immutable'; END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_advantage_contract_terms_immutable ON advantage_contracts")
        connection.execute("""CREATE TRIGGER trg_advantage_contract_terms_immutable BEFORE UPDATE OF contract_number,application_id,client_id,merchant_id,currency,cash_price_cents,promotional_price_cents,down_payment_cents,principal_cents,total_repayment_cents,installment_count,accepted_at ON advantage_contracts FOR EACH ROW EXECUTE FUNCTION reject_advantage_contract_term_mutation()""")
        connection.execute("""CREATE OR REPLACE FUNCTION reject_advantage_installment_term_mutation() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'Installment terms are immutable'; END; $$ LANGUAGE plpgsql""")
        connection.execute("DROP TRIGGER IF EXISTS trg_advantage_installment_terms_immutable ON advantage_installments")
        connection.execute("""CREATE TRIGGER trg_advantage_installment_terms_immutable BEFORE UPDATE OF contract_id,installment_number,due_at,amount_cents ON advantage_installments FOR EACH ROW EXECUTE FUNCTION reject_advantage_installment_term_mutation()""")
