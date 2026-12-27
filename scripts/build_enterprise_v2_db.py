"""Build the synthetic SaaS fixture without touching the Olist database."""

import argparse
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import random
import sqlite3
from tempfile import TemporaryDirectory

DEFAULT_DB = Path(__file__).resolve().parents[1] / "workspace/enterprise_saas_v2.sqlite"

SCHEMA = """
CREATE TABLE regions (
    region_id INTEGER NOT NULL,
    region_name TEXT NOT NULL,
    PRIMARY KEY (region_id)
);
CREATE TABLE countries (
    country_code TEXT NOT NULL,
    region_id INTEGER NOT NULL REFERENCES regions(region_id),
    PRIMARY KEY (country_code)
);
CREATE TABLE account_segments (
    segment_id INTEGER NOT NULL,
    segment_name TEXT NOT NULL,
    PRIMARY KEY (segment_id)
);
CREATE TABLE sales_reps (
    rep_id INTEGER NOT NULL,
    rep_name TEXT NOT NULL,
    region_id INTEGER NOT NULL REFERENCES regions(region_id),
    PRIMARY KEY (rep_id)
);
CREATE TABLE campaigns (
    campaign_id INTEGER NOT NULL,
    campaign_name TEXT NOT NULL,
    rep_id INTEGER NOT NULL REFERENCES sales_reps(rep_id),
    PRIMARY KEY (campaign_id)
);
CREATE TABLE accounts (
    account_billing_id INTEGER NOT NULL,
    org_unique_id INTEGER NOT NULL,
    country_code TEXT NOT NULL REFERENCES countries(country_code),
    segment_id INTEGER NOT NULL REFERENCES account_segments(segment_id),
    rep_id INTEGER NOT NULL REFERENCES sales_reps(rep_id),
    campaign_id INTEGER REFERENCES campaigns(campaign_id),
    PRIMARY KEY (account_billing_id)
);
CREATE TABLE account_contacts (
    contact_id INTEGER NOT NULL,
    account_billing_id INTEGER NOT NULL REFERENCES accounts(account_billing_id),
    contact_role TEXT NOT NULL,
    PRIMARY KEY (contact_id)
);
CREATE TABLE business_units (
    bu_id INTEGER NOT NULL,
    bu_name TEXT NOT NULL,
    PRIMARY KEY (bu_id)
);
CREATE TABLE product_families (
    product_family_id INTEGER NOT NULL,
    family_name TEXT NOT NULL,
    bu_id INTEGER NOT NULL REFERENCES business_units(bu_id),
    PRIMARY KEY (product_family_id)
);
CREATE TABLE products_catalog (
    product_id INTEGER NOT NULL,
    sku_name TEXT NOT NULL,
    product_family_id INTEGER NOT NULL REFERENCES product_families(product_family_id),
    PRIMARY KEY (product_id)
);
CREATE TABLE plan_tiers (
    tier_id INTEGER NOT NULL,
    tier_name TEXT NOT NULL,
    monthly_fee REAL NOT NULL,
    PRIMARY KEY (tier_id)
);
CREATE TABLE discount_codes (
    discount_id INTEGER NOT NULL,
    code TEXT NOT NULL,
    discount_pct INTEGER NOT NULL,
    PRIMARY KEY (discount_id)
);
CREATE TABLE subscriptions (
    subscription_id INTEGER NOT NULL,
    account_billing_id INTEGER NOT NULL REFERENCES accounts(account_billing_id),
    tier_id INTEGER NOT NULL REFERENCES plan_tiers(tier_id),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    PRIMARY KEY (subscription_id)
);
CREATE TABLE invoices (
    invoice_id INTEGER NOT NULL,
    account_billing_id INTEGER NOT NULL REFERENCES accounts(account_billing_id) UNIQUE,
    subscription_id INTEGER NOT NULL REFERENCES subscriptions(subscription_id),
    issued_at TEXT NOT NULL,
    invoice_status TEXT NOT NULL,
    PRIMARY KEY (invoice_id)
);
CREATE TABLE invoice_lines (
    invoice_id INTEGER NOT NULL REFERENCES invoices(invoice_id),
    line_no INTEGER NOT NULL,
    product_id INTEGER NOT NULL REFERENCES products_catalog(product_id),
    net_amount REAL NOT NULL,
    tax_amount REAL NOT NULL,
    discount_id INTEGER REFERENCES discount_codes(discount_id),
    PRIMARY KEY (invoice_id, line_no)
);
CREATE TABLE invoice_payments (
    invoice_id INTEGER NOT NULL REFERENCES invoices(invoice_id),
    payment_seq INTEGER NOT NULL,
    payment_channel TEXT NOT NULL,
    paid_amount REAL NOT NULL,
    PRIMARY KEY (invoice_id, payment_seq)
);
CREATE TABLE credit_notes (
    credit_id INTEGER NOT NULL,
    invoice_id INTEGER NOT NULL REFERENCES invoices(invoice_id),
    credit_amount REAL NOT NULL,
    PRIMARY KEY (credit_id)
);
CREATE TABLE support_tickets (
    ticket_id INTEGER NOT NULL,
    account_billing_id INTEGER NOT NULL REFERENCES accounts(account_billing_id),
    priority TEXT NOT NULL,
    closed_at TEXT,
    PRIMARY KEY (ticket_id)
);
CREATE TABLE ticket_events (
    event_id INTEGER NOT NULL,
    ticket_id INTEGER NOT NULL REFERENCES support_tickets(ticket_id),
    event_type TEXT NOT NULL,
    PRIMARY KEY (event_id)
);
CREATE TABLE feature_usage_daily (
    subscription_id INTEGER NOT NULL REFERENCES subscriptions(subscription_id),
    usage_date TEXT NOT NULL,
    active_users INTEGER NOT NULL,
    PRIMARY KEY (subscription_id, usage_date)
);
"""


def populate(db, seed):
    rng = random.Random(seed)

    def add(table, *values):
        placeholders = ", ".join("?" for _ in values)
        db.execute(f"INSERT INTO {table} VALUES ({placeholders})", values)

    countries = ["CN", "JP", "US", "CA", "DE", "FR"]
    for j, name in enumerate(["APAC", "AMER", "EMEA"], 1):
        add("regions", j, name)
        add("account_segments", j, ["SMB", "Mid", "Enterprise"][j-1])
        add("business_units", j, ["Cloud", "Analytics", "Security"][j-1])
        add("plan_tiers", j, ["Basic", "Pro", "Plus"][j-1], 50 * j)
        add("discount_codes", j, f"SAVE{5*j}", 5*j)
    for j, code in enumerate(countries):
        add("countries", code, j // 2 + 1)
        add("sales_reps", j+1, f"Rep {j+1}", j // 2 + 1)
        add("campaigns", j+1, f"Summit {code}", j+1)
        family = ["Compute", "Storage", "BI", "ETL", "IAM", "Audit"][j]
        add("product_families", j+1, family, j // 2 + 1)
        for k in range(3):
            add("products_catalog", 3*j+k+1, f"{family}-{k+1}", j+1)

    event = 0
    for i in range(1, 181):
        org = (i-1) % 103 + 1
        country = org % 6
        day = date(2026, 1, 1) + timedelta(days=2*i)
        issued = day.isoformat()
        add("accounts", i, org, countries[country], org % 3 + 1, country+1,
            country+1 if org % 4 else None)
        add("account_contacts", i, i, rng.choice(["admin", "finance"]))
        add("subscriptions", i, i, rng.randint(1, 3), issued,
            (day + timedelta(days=30)).isoformat() if i % 5 == 0 else None)
        status = rng.choice(["open", "void", "uncollectible"]) if i % 4 == 0 else "paid"
        add("invoices", i, i, i, issued, status)
        count = 0 if i % 13 == 0 else rng.randint(1, 4)
        gross = 0
        for line in range(1, count+1):
            net = rng.randint(1, 16) * 25
            tax = net * 0.08
            gross += net + tax
            add("invoice_lines", i, line, rng.randint(1, 18), net, tax,
                rng.randint(1, 3) if line % 2 == 0 else None)
        if status == "paid":
            parts = 2 if i % 3 == 0 and gross else 1
            for seq in range(1, parts+1):
                add("invoice_payments", i, seq, rng.choice(["wire", "card", "ach", "wallet"]),
                    gross / parts)
            if i % 7 == 0 and gross:
                add("credit_notes", i, i, 10)
                add("credit_notes", 180+i, i, 5)
        if i % 2:
            add("support_tickets", i, i, rng.choice(["high", "low"]),
                None if i % 3 else issued)
            for kind in (["opened", "closed"] if i % 3 == 0 else ["opened", "assigned"]):
                event += 1
                add("ticket_events", event, i, kind)
        for offset in range(3):
            add("feature_usage_daily", i, (day + timedelta(days=offset)).isoformat(),
                rng.randrange(100))


def build_db(path=DEFAULT_DB, seed=20261227):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / "fixture.sqlite"
        with closing(sqlite3.connect(temp)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript(SCHEMA)
            populate(db, seed)
            if db.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError("Foreign key violations")
        temp.replace(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_DB)
    build_db(parser.parse_args().out)
