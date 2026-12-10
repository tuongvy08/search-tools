"""Verifier độc lập cho specs/machine-api-limit-200/VERIFICATION.md (V1..V4).

Chạy bản mới (working tree) và bản gốc a897472 trên CÙNG một database tạm rồi so từng byte.
PYTHONPATH=tests:. DATABASE_URL=... .venv/bin/python -m unittest discover -s tests/independent -p 'test_machine_api_limit200*.py'
"""

import ast
import json
import os
import subprocess
import sys
import types
import unittest
import uuid
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("FLASK_SECRET_KEY", "machine-api-test-only")

import pg_temp_db
import machine_api
from test_machine_api import MachineApiBase, token_entry, ALL_PERMISSIONS

ROOT = Path(__file__).resolve().parents[2]
BASE_REV = "a897472"
TODAY = date.today()
PRODUCTS = "/machine/v1/products"
BATCH = "/machine/v1/products/batch"


def _base_source():
    return subprocess.check_output(["git", "show", f"{BASE_REV}:machine_api.py"], cwd=ROOT).decode("utf-8")


def _load_base_module():
    module = types.ModuleType("machine_api_base_limit200")
    module.__file__ = str(ROOT / "machine_api.py")
    sys.modules[module.__name__] = module
    exec(compile(_base_source(), "a897472/machine_api.py", "exec"), module.__dict__)
    return module


def _strict_json(data):
    def reject(value):
        raise AssertionError("non standard JSON constant " + value)
    return json.loads(data, parse_constant=reject)


class SourceDiffTests(unittest.TestCase):
    def test_only_the_internal_cap_changed_in_the_ast(self):
        old = ast.parse(_base_source())
        new = ast.parse((ROOT / "machine_api.py").read_text(encoding="utf-8"))
        differing = [(ast.unparse(a), ast.unparse(b)) for a, b in zip(old.body, new.body) if ast.dump(a) != ast.dump(b)]
        self.assertEqual(len(old.body), len(new.body))
        self.assertEqual(differing, [("INTERNAL_MAX_LIMIT = 50", "INTERNAL_MAX_LIMIT = 200")])


@unittest.skipUnless(pg_temp_db.probe_postgres_reachable(), "isolated local PostgreSQL required")
class Limit200Base(MachineApiBase):
    @classmethod
    def seed(cls):
        cls.base = _load_base_module()
        with cls.conn.cursor() as cur:
            pg_temp_db.apply_brand_master_and_currency_migrations(cur)
        for brand, currency in (("ALPHA", "USD"), ("BETA", "EUR"), ("GAMMA", "VND"), ("DELTA", "GBP")):
            cls.sql("INSERT INTO brand_master(name, normalized_name, currency_code) VALUES (%s,%s,%s) "
                    "ON CONFLICT (name) DO UPDATE SET currency_code = EXCLUDED.currency_code",
                    (brand, brand.casefold(), currency))
        for currency, rate in (("USD", 25000), ("EUR", 27000), ("VND", 1)):
            cls.sql("INSERT INTO currency_rates(currency_code, rate_vnd) VALUES (%s,%s) "
                    "ON CONFLICT (currency_code) DO UPDATE SET rate_vnd = EXCLUDED.rate_vnd", (currency, rate))
        cls.sql("DELETE FROM currency_rates WHERE currency_code = 'GBP'")  # DELTA: thiếu tỷ giá
        cls.team = cls.sql("INSERT INTO teams(name, permission_keys) VALUES ('V-khach', %s) RETURNING id",
                           (ALL_PERMISSIONS,))[0][0]
        for brand in ("ALPHA", "BETA"):
            cls.sql("INSERT INTO team_brands(team_id, brand) VALUES (%s,%s)", (cls.team, brand))
        statuses = dict(cls.sql("SELECT stable_key, id FROM regulatory_statuses"))
        cls.sql("INSERT INTO regulatory_rules(status_id, rule_type, rule_label, match_field, match_value, note) "
                "VALUES (%s,'','','cas','64-17-5','ghi chu etanol')", (statuses["CAN_GIAY_PHEP"],))

        brands = ("ALPHA", "BETA", "GAMMA", "DELTA")
        prices = ("10", "nan", "inf", "1e308", "", None, "abc", "-5", "12.5")

        def product(name, code, cas, brand, size, price, ship, note="ghi-chu"):
            cls.sql("INSERT INTO products(name, code, cas, brand, size, price, ship, note, source_brand) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", (name, code, cas, brand, size, price, ship, note, brand))

        # 260 sản phẩm: khớp theo tên 'capx', mã 'CPX-', CAS 64-17-5
        for i in range(260):
            product(f"Capx compound {i:03d}", f"CPX-{i:03d}", "64-17-5", brands[i % 4],
                    None if i % 37 == 5 else f"{1 + i % 5}L", prices[i % len(prices)], "1e308" if i % 9 == 3 else "1.2",
                    None if i % 11 == 0 else "ghi-chu")
        for prefix, code, n in (("Twohundred", "EX0", 200), ("Twooone", "EX1", 201), ("Twofive", "EX5", 205)):
            for i in range(n):
                product(f"{prefix} item {i:03d}", f"{code}-{i:03d}", "", brands[i % 4], "1L", "10", "1")

        snapshot = str(uuid.uuid4())
        cls.sql("INSERT INTO stock_snapshots(id, source_kind, actor, row_count, content_sha256) "
                "VALUES (%s,'IMPORT','v',1,'x')", (snapshot,))

        def stock(code, cas, brand, size, qty, expiry):
            cls.sql("INSERT INTO stock_items(snapshot_id,name,code,cas,brand,size,stock_price_vnd,quantity,expiry_date,"
                    "brand_norm,code_norm,size_norm,cas_norm,stock_note) VALUES (%s,'v',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'ghi-chu-kho')",
                    (snapshot, code, cas, brand, size, "NaN" if code.endswith("7") else 5000, qty, expiry,
                     brand.casefold(), code.casefold(), size.casefold(), cas.casefold() or None))

        for i in range(0, 260, 3):
            stock(f"CPX-{i:03d}", "64-17-5", brands[i % 4], f"{1 + i % 5}L", i % 7,
                  (None, TODAY + timedelta(days=300), TODAY - timedelta(days=40))[i % 3 if i % 2 else 0])
            if i % 12 == 0:
                stock(f"CPX-{i:03d}", "64-17-5", brands[i % 4], "9L", 2, TODAY + timedelta(days=45))
        for i in range(25):  # mã chỉ có trong kho, để gợi ý same_cas
            stock(f"ONLY-{i:02d}", "64-17-5", brands[i % 4], "1L", 1 + i, None)
        cls.sql("UPDATE stock_state SET active_snapshot_id=%s, revision=revision+1", (snapshot,))

        cls.tokens = {n: "stm_test_v_" + n + "_" + uuid.uuid4().hex for n in ("cust", "int")}
        cls.write_tokens([
            token_entry(cls.tokens["cust"], "v-cust", cls.team),
            token_entry(cls.tokens["int"], "v-int", None, profile="internal", allowed_ips=["198.51.100.0/24"]),
        ])

    def setUp(self):
        super().setUp()
        for patcher in (mock.patch.dict(os.environ, {"MACHINE_INTERNAL_DATABASE_URL": self.dsn}),
                        mock.patch.object(self.base, "CONFIG_RECHECK_SECONDS", 0.0)):
            patcher.start()
            self.addCleanup(patcher.stop)
        for module in (machine_api, self.base):
            module.token_store.reset()
            module.rate_limiter.reset()
            for name in ("access_log",):
                p = mock.patch.object(getattr(module, name), "disabled", True)
                p.start()
                self.addCleanup(p.stop)
        self.base.app.testing = False
        self.base_client = self.base.app.test_client()

    def call(self, path, token="int", query=None, body=None, new=True):
        module = machine_api if new else self.base
        module.rate_limiter.reset()
        client = self.client if new else self.base_client
        kwargs = {"headers": {"Authorization": "Bearer " + self.tokens[token]},
                  "environ_overrides": {"REMOTE_ADDR": "198.51.100.7"}}
        if query is not None:
            kwargs["query_string"] = query
        if body is None:
            return client.get(path, **kwargs)
        return client.post(path, json=body, **kwargs)

    def ok(self, q, token="int", limit=None, new=True):
        query = [("q", q)] + ([("limit", limit)] if limit is not None else [])
        response = self.call(PRODUCTS, token, query=query, new=new)
        self.assertEqual(response.status_code, 200, (q, limit, response.get_data(as_text=True)[:200]))
        return _strict_json(response.get_data())

    def same(self, path, token="int", query=None, body=None):
        new = self.call(path, token, query, body, new=True)
        old = self.call(path, token, query, body, new=False)
        self.assertEqual((new.status_code, new.get_data()), (old.status_code, old.get_data()), (path, token, query, body))
        return new


class V1_InternalUpTo200(Limit200Base):
    def test_every_limit_51_to_200_returns_exactly_that_many_and_is_a_prefix(self):
        full = self.ok("capx", limit="200")
        self.assertEqual((full["count"], full["more"], len(full["results"])), (200, True, 200))
        self.assertEqual(len({r["code"] for r in full["results"]}), 200)
        for limit in range(1, 201):
            page = self.ok("capx", limit=str(limit))
            self.assertEqual((page["count"], page["more"]), (limit, True), limit)
            self.assertEqual(page["results"], full["results"][:limit], limit)

    def test_prefix_property_for_code_and_cas_queries(self):
        for q in ("CPX-", "64-17-5", "compound"):
            full = self.ok(q, limit="200")
            self.assertEqual(full["count"], 200, q)
            for limit in (1, 20, 50, 51, 199):
                self.assertEqual(self.ok(q, limit=str(limit))["results"], full["results"][:limit], (q, limit))

    def test_above_200_is_clamped_without_error(self):
        full = self.ok("capx", limit="200")
        for asked in ("201", "205", "260", "500", "1000000", "000201", "9" * 100, "9" * 4000):
            body = self.ok("capx", limit=asked)
            self.assertEqual((body["count"], body["more"]), (200, True), asked[:20])
            self.assertEqual(body["results"], full["results"], asked[:20])

    def test_more_flag_at_the_boundary(self):
        for q, total in (("twohundred", 200), ("twooone", 201), ("twofive", 205)):
            self.assertEqual(self.sql("SELECT count(*) FROM products WHERE name ILIKE %s", (q + "%",))[0][0], total)
            for asked in ("200", "201", "1000000"):
                body = self.ok(q, limit=asked)
                self.assertEqual((body["count"], body["more"]), (200, total > 200), (q, asked))
            self.assertEqual(self.ok(q, limit="199")["more"], True)

    def test_dirty_price_stock_and_compliance_beyond_position_50(self):
        tail = self.ok("capx", limit="200")["results"][50:]
        self.assertEqual(len(tail), 150)
        statuses = {item["price"]["price_status"] for item in tail}
        self.assertTrue({"OK", "INVALID_PRICE_DATA", "NO_PRICE_DATA"} <= statuses, statuses)
        self.assertTrue(any(i["price"]["unit_price_vnd"] is None and i["price"]["currency"] == "GBP" for i in tail))
        self.assertTrue(all(i["compliance"]["state"] == "RULE" for i in tail))
        in_stock = 0
        for item in tail:
            expected = self.sql(
                "SELECT coalesce(sum(quantity),0), count(*) FROM stock_items i JOIN stock_state s "
                "ON s.active_snapshot_id=i.snapshot_id WHERE code_norm=%s", (item["code"].casefold(),))[0]
            available = self.sql(
                "SELECT coalesce(sum(quantity),0) FROM stock_items i JOIN stock_state s ON s.active_snapshot_id=i.snapshot_id "
                "WHERE code_norm=%s AND quantity>0 AND (expiry_date IS NULL OR expiry_date >= current_date)",
                (item["code"].casefold(),))[0][0]
            self.assertEqual(item["stock"]["quantity"], available, item["code"])
            self.assertEqual(item["stock"]["lots_total"], expected[1], item["code"])
            self.assertTrue(item["stock"]["same_cas"], item["code"])
            in_stock += item["stock"]["status"] == "IN_STOCK"
        self.assertGreater(in_stock, 10)


class V2_UpTo50Unchanged(Limit200Base):
    def test_every_limit_up_to_50_is_byte_identical(self):
        for q in ("capx", "CPX-", "CPX-007", "64-17-5", "compound 1", "twofive", "no-such-thing"):
            self.same(PRODUCTS, query=[("q", q)])
            self.same(PRODUCTS, query=[("q", q), ("limit", "")])
            for limit in range(1, 51):
                self.same(PRODUCTS, query=[("q", q), ("limit", str(limit))])

    def test_default_is_still_20(self):
        for query in ([("q", "capx")], [("q", "capx"), ("limit", "")]):
            self.assertEqual(self.same(PRODUCTS, query=query).get_json()["count"], 20)

    def test_invalid_limits_still_400_and_identical(self):
        bad = [[("limit", v)] for v in ("0", "00", "-1", "abc", "1.5", "+5", " 50", "50 ", "1e2", "²", "١٠٠")]
        bad += [[("limit", "10"), ("limit", "200")], [("limit", ""), ("limit", "")]]
        for extra in bad:
            self.assertEqual(self.same(PRODUCTS, query=[("q", "capx")] + extra).status_code, 400, extra)

    def test_absurdly_long_number_is_clamped_not_an_error(self):
        # 5000 chữ số: vượt trần nên được kẹp, mỗi bản theo trần của nó (không phải ca limit <= 50).
        huge = "9" * 5000
        old, new = self.ok("capx", limit=huge, new=False), self.ok("capx", limit=huge)
        self.assertEqual((old["count"], new["count"]), (50, 200))
        self.assertEqual(new["results"][:50], old["results"])


class V3_CustomerUnchanged(Limit200Base):
    def test_customer_is_capped_at_10_and_identical(self):
        for q in ("capx", "CPX-", "64-17-5", "twofive"):
            for extra in ([], [("limit", "10")], [("limit", "11")], [("limit", "50")], [("limit", "200")], [("limit", "1000")],
                          [("limit", "200"), ("profile", "internal")]):
                response = self.same(PRODUCTS, token="cust", query=[("q", q)] + extra)
                body = response.get_json()
                self.assertEqual((response.status_code, body["count"]), (200, 10))
                self.assertTrue({r["brand"] for r in body["results"]} <= {"ALPHA", "BETA"})
                text = response.get_data(as_text=True)
                for key in ('"price"', '"note"', '"lots"', '"stock_note"', '"unit_price_vnd"', "ghi-chu"):
                    self.assertNotIn(key, text, (q, extra))

    def test_openapi_identical(self):
        new = self.client.get("/machine/v1/openapi.json").get_data()
        self.assertEqual(new, self.base_client.get("/machine/v1/openapi.json").get_data())


class V4_BatchStockComplianceUnchanged(Limit200Base):
    def test_batch_identical_and_still_capped(self):
        items = [{"cas": "64-17-5", "ref": "r1"}, {"code": "CPX-003"}, {"code": "CPX-199"}, {"cas": "0-00-0"}, {"bad": 1}]
        for token, cap, default in (("int", 50, 20), ("cust", 10, 10)):
            for per in (None, 1, 20, 49, 50, 51, 200, 999, 10 ** 12, 0, -1, "200", 1.5, True):
                body = {"items": items, "include": ["compliance", "stock"]}
                if per is not None:
                    body["max_per_item"] = per
                response = self.same(BATCH, token=token, body=body)
                if response.status_code != 200:
                    self.assertEqual(response.status_code, 400)
                    continue
                payload = response.get_json()
                self.assertEqual(payload["max_per_item"], default if per is None else min(per, cap))
                self.assertTrue(all(len(i["results"]) <= cap for i in payload["items"]))
                self.assertEqual(len(payload["items"][0]["results"]), min(per or default, cap))

    def test_total_cap_10000_unchanged(self):
        at = self.same(BATCH, body={"items": [{"cas": "64-17-5"}] * 200, "max_per_item": 200})
        self.assertEqual(at.status_code, 200)
        self.assertEqual(sum(len(i["results"]) for i in at.get_json()["items"]), 10000)
        over = self.same(BATCH, body={"items": [{"cas": "64-17-5"}] * 201, "max_per_item": 200})
        self.assertEqual((over.status_code, over.get_json()["error"]), (400, "too_many_results"))

    def test_stock_and_compliance_identical(self):
        for token in ("int", "cust"):
            for query in ([("code", "CPX-000")], [("cas", "64-17-5")], [("cas", "64-17-5"), ("limit", "200")],
                          [("code", "ONLY-07")], [("code", "ZZZ")]):
                self.same("/machine/v1/stock", token=token, query=query)
            for cas in ("64-17-5", "50-00-0", "bad"):
                self.same("/machine/v1/compliance", token=token, query=[("cas", cas)])


# Không để unittest chạy lại các lớp/ca của MachineApiBase (không có test_ ở lớp nền).
del MachineApiBase

if __name__ == "__main__":
    unittest.main()
