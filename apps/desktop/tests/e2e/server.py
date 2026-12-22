"""端到端测试用的服务端：临时数据库、真正的 HTTP 服务、两家备好数据的企业。

启动好以后打印一行 JSON，说明地址和账号；关掉标准输入就停。control 是只给测试查库用的小接口。
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "server"))
from tests.support import CHECKS, PORT, Shop, rows  # noqa: E402

a, b = Shop("甲店"), Shop("乙店")
code = b.post("/members", {"phone": a.phone, "name": "老板", "role": "admin"})["code"]
a.post("/join", {"company": b.id, "code": code})
a.post("/choose", {"company": a.id})
water = a.product("矿泉水", barcode="6901234567892", trade_price="2", retail_price="3")
tea = a.product("绿茶", barcode="6909876543210", trade_price="4", retail_price="5", units=[{"name": "箱", "factor": "12", "barcode": "16909876543217"}])
supplier, customer = a.party("supplier", "大河批发"), a.party("customer", "张记小店", phone="13900000000", address="东街 1 号")
a.doc("purchase", [(water, 100, 1), (tea, 100, 2)], party=supplier)
sale = a.doc("sale", [(water, 3, 2), (tea, 2, 4)], party=customer)
sales = a.staff("sales")
b.product("乙店的货", barcode="6900000000001")


class Control(BaseHTTPRequestHandler):
    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if q["do"] == "rows":
            out = [dict(r) for r in rows(q["sql"], *q.get("args", []), db_name=q.get("db", "biz0"))]
        elif q["do"] == "check":
            out = [name for name, sql in CHECKS.items() if rows(sql, q["company"])]
        else:
            out = a.call(q["method"], q["path"], json=q.get("body"))
        body = json.dumps(out, default=str).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


control = HTTPServer(("127.0.0.1", 0), Control)
threading.Thread(target=control.serve_forever, daemon=True).start()
print(json.dumps({
    "server": f"http://127.0.0.1:{PORT}", "control": f"http://127.0.0.1:{control.server_port}", "phone": a.phone, "sales": sales.phone, "password": "test1234",
    "a": a.id, "b": b.id, "water": water, "tea": tea, "customer": customer, "sale": sale,
}), flush=True)
sys.stdin.read()
