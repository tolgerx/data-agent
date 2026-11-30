import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

try:
    from scripts.build_olist_db import OLIST_SCHEMA_SQL
except ModuleNotFoundError:  # 允许直接以 python scripts/build_boundary_db.py 运行
    from build_olist_db import OLIST_SCHEMA_SQL


EXPECTED_METRICS = {
    "delivered_orders": 3,
    "merchandise_gmv": 280.0,
    "average_order_value": 93.33,
    "delivered_payment_amount": 350.0,
    "delivered_unique_customers": 2,
}


def create_boundary_database(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.executescript(OLIST_SCHEMA_SQL)

        connection.executemany(
            "INSERT INTO customers VALUES (?, ?, ?, ?, ?)",
            [
                ("c1", "u1", "01001", "sao paulo", "SP"),
                ("c2", "u1", "01001", "sao paulo", "SP"),
                ("c3", "u2", "20010", "rio de janeiro", "RJ"),
                ("c4", "u3", "20020", "rio de janeiro", "RJ"),
                ("c5", "u4", "30110", "belo horizonte", "MG"),
            ],
        )

        connection.executemany(
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "b1",
                    "c1",
                    "delivered",
                    "2018-01-31 23:50:00",
                    "2018-02-01 00:10:00",
                    "2018-02-01 12:00:00",
                    "2018-02-05 15:00:00",
                    "2018-02-15 00:00:00",
                ),
                (
                    "b2",
                    "c2",
                    "delivered",
                    "2018-02-01 00:05:00",
                    "2018-02-01 00:20:00",
                    "2018-02-02 10:00:00",
                    "2018-02-08 18:00:00",
                    "2018-02-20 00:00:00",
                ),
                (
                    "b3",
                    "c3",
                    "delivered",
                    "2018-02-15 12:00:00",
                    "2018-02-15 12:15:00",
                    "2018-02-16 09:00:00",
                    "2018-02-20 14:00:00",
                    "2018-02-28 00:00:00",
                ),
                (
                    "b4",
                    "c4",
                    "canceled",
                    "2018-02-16 09:00:00",
                    "2018-02-16 09:10:00",
                    None,
                    None,
                    "2018-03-01 00:00:00",
                ),
                (
                    "b5",
                    "c5",
                    "shipped",
                    "2018-02-17 10:00:00",
                    "2018-02-17 10:30:00",
                    "2018-02-18 08:00:00",
                    None,
                    "2018-03-05 00:00:00",
                ),
            ],
        )

        connection.executemany(
            "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("p1", "cama_mesa_banho", 40, 200, 2, 800, 30, 10, 20),
                ("p2", "pc_gamer", 35, 300, 3, 1200, 25, 15, 25),
                ("p3", None, None, None, None, 500, 20, 10, 15),
                ("p4", "beleza_saude", 30, 150, 1, 300, 15, 8, 12),
            ],
        )

        connection.executemany(
            "INSERT INTO product_category_name_translation VALUES (?, ?)",
            [
                ("cama_mesa_banho", "bed_bath_table"),
                ("beleza_saude", "health_beauty"),
            ],
        )

        connection.executemany(
            "INSERT INTO order_items VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("b1", 1, "p1", "s1", "2018-02-02 23:50:00", 100.0, 15.0),
                ("b1", 2, "p1", "s1", "2018-02-02 23:50:00", 100.0, 10.0),
                ("b2", 1, "p2", "s2", "2018-02-03 00:05:00", 50.0, 10.0),
                ("b2", 2, "p3", "s2", "2018-02-03 00:05:00", 30.0, 5.0),
                ("b4", 1, "p4", "s3", "2018-02-18 09:00:00", 500.0, 20.0),
                ("b5", 1, "p1", "s1", "2018-02-19 10:00:00", 200.0, 10.0),
            ],
        )

        connection.executemany(
            "INSERT INTO order_payments VALUES (?, ?, ?, ?, ?)",
            [
                ("b1", 1, "credit_card", 2, 125.0),
                ("b1", 2, "voucher", 1, 100.0),
                ("b2", 1, "boleto", 1, 95.0),
                ("b3", 1, "credit_card", 1, 30.0),
                ("b4", 1, "credit_card", 1, 520.0),
                ("b5", 1, "debit_card", 1, 210.0),
            ],
        )

        fk_violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            raise ValueError(f"边界实例外键校验失败：{fk_violations}")


def main() -> int:
    parser = argparse.ArgumentParser(description="构建可手算核验的 Olist 边界实例数据库")
    parser.add_argument(
        "--out", type=Path, default=Path("workspace/olist_boundary.sqlite")
    )
    args = parser.parse_args()
    create_boundary_database(args.out)
    print(
        json.dumps(
            {
                "boundary_db": str(args.out.resolve()),
                "expected_metrics": EXPECTED_METRICS,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
