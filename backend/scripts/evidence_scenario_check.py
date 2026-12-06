#!/usr/bin/env python3
"""跨期公报证据卷——任务书全流程验收脚本（仅用 Python 标准库）。

默认在一次性临时目录中启动独立 uvicorn（临时 SQLite + 证据包目录），
按任务书顺序驱动完整场景并断言最终不变量；也可用 ``--base-url`` 对已运行的
服务（例如 127.0.0.1:8000）回放：

    .venv/bin/python scripts/evidence_scenario_check.py
    .venv/bin/python scripts/evidence_scenario_check.py --base-url http://127.0.0.1:8000

脚本会把下载到的首卷/补卷 zip 保存到独立空目录并校验 sha256 与条目，
不会解压或执行其中任何内容。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlencode

BACKEND_DIR = Path(__file__).resolve().parents[1]

FIRST_VOLUME = "EV-2025-W1-001"
LATE_NO = "LATE-W1-001"
REVIEW_NO = "GR-2025-W1-01"
DOWNLOAD_NO = "DL-EV-2025-W1-001"
SUPPLEMENT_NO = "EV-2025-W1-BU-001"
COMPILER = "张长江"
CLERK = "秦归期"
APPROVER = "沈卷审"
OTHER = "何立"

FAILURES: list[str] = []
CHECKS = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    flag = "PASS" if condition else "FAIL"
    print(f"[{flag}] {name}" + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        FAILURES.append(f"{name} {detail}")


class Client:
    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")

    def request(self, method: str, path: str, body: dict | None = None,
                raw: bool = False):
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = resp.read()
                status = resp.status
                resp_headers = dict(resp.headers)
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            status = exc.code
            resp_headers = dict(exc.headers)
        if raw:
            return status, payload, resp_headers
        try:
            return status, json.loads(payload.decode("utf-8")), resp_headers
        except json.JSONDecodeError:
            return status, payload.decode("utf-8", "replace"), resp_headers

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, body: dict | None = None):
        return self.request("POST", path, body or {})

    def download(self, path: str, dest: Path) -> tuple[int, bytes, dict]:
        status, payload, headers = self.request("GET", path, raw=True)
        dest.write_bytes(payload)
        return status, payload, headers


def wait_health(client: Client, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, data, _ = client.get("/api/health")
            if status == 200 and isinstance(data, dict) and data.get("ok"):
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def spawn_server(workdir: Path, port: int) -> subprocess.Popen:
    db_dir = workdir / "db"
    pkg_dir = workdir / "packages"
    dl_dir = workdir / "downloads"
    db_dir.mkdir(parents=True, exist_ok=True)
    pkg_dir.mkdir(parents=True, exist_ok=True)
    dl_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["WORKBENCH_DB"] = str(db_dir / "workbench.sqlite3")
    env["WORKBENCH_EVIDENCE_DB"] = str(db_dir / "evidence.sqlite3")
    env["EVIDENCE_PACKAGE_DIR"] = str(pkg_dir)
    log_path = workdir / "server.log"
    log = log_path.open("wb")
    # 驱动脚本本身只用标准库；启动服务时优先使用仓库自带 venv（含 fastapi/uvicorn）。
    venv_python = BACKEND_DIR / ".venv" / "bin" / "python"
    python_bin = str(venv_python) if venv_python.exists() else sys.executable
    proc = subprocess.Popen(
        [python_bin, "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(BACKEND_DIR), env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    proc._log = log  # type: ignore[attr-defined]
    proc._workdir = workdir  # type: ignore[attr-defined]
    return proc


def run_scenario(client: Client, dl_dir: Path) -> None:
    print("\n== A. 初始态势：首卷待批准、一份未完成下载、一项可办理归期复核 ==")
    status, state, _ = client.get("/api/evidence/state")
    check("state 200", status == 200, f"status={status}")
    vol = state["volumes"][0]
    check("首卷号正确", vol["卷号"] == FIRST_VOLUME, vol.get("卷号"))
    check("首卷初始待批准", vol["status"] == "待批准", vol["status"])
    s = state["summary"]
    check("W1 三条采用观测", s["首卷采用观测数"] == 3, str(s["首卷采用观测数"]))
    check("三条事实编号", s["W1三条采用事实"] == ["OBS-W1-01", "OBS-W1-02", "OBS-W1-03"],
          str(s["W1三条采用事实"]))
    check("恰好一项可办理归期复核", s["可办理归期复核数"] == 1,
          str(s["可办理归期复核数"]))
    review = state["reviews"][0]
    check("归期复核号/状态", review["复核号"] == REVIEW_NO and review["status"] == "待确认"
          and review.get("可办理") is True, json.dumps(review, ensure_ascii=False))
    dl = state["downloads"][0]
    check("原下载请求已发起且未完成", dl["请求号"] == DOWNLOAD_NO
          and dl["请求人"] == COMPILER and dl["status"] == "已发起",
          json.dumps(dl, ensure_ascii=False))
    early = [x for x in state["supplements"] if x["申请号"] == "SUP-EV-2025-W1-001"][0]
    check("同一用户早期补卷试办已退回留痕", early["申请人"] == COMPILER
          and early["status"] == "已退回" and "确认" in early["退回原因"],
          early.get("退回原因", ""))
    w2 = [o for o in state["observations"] if o["批次"] == "W2"]
    check("W2 两条观测均未入卷", len(w2) == 2 and all(o["入卷状态"] == "未入卷" for o in w2),
          json.dumps([(o["观测编号"], o["入卷状态"]) for o in w2], ensure_ascii=False))
    inv = state["invariants"]
    check("初始不变量成立", inv["原公报三条采用事实仍可核验"] and inv["W2未入卷"]
          and inv["W1归期复核初始保留一项可办理"], json.dumps(inv, ensure_ascii=False))

    status, rc0, _ = client.get(
        "/api/groundwater/receipt-check?" + urlencode({"迟报编号": LATE_NO}))
    check("初始回执核对 200", status == 200, f"status={status}")
    check("初始承接方未锁定", "尚未锁定" in rc0["承接判定"]["承接方"],
          rc0["承接判定"]["承接方"])

    print("\n== B. 复核确认前，同一用户以同一迟报试办补卷（应被退回） ==")
    status, resp, _ = client.post("/api/evidence/supplements", {
        "关联迟报编号": LATE_NO, "申请人": COMPILER,
        "申请人角色": "编制人（原首卷下载人）",
    })
    check("早期补卷请求返回业务拒绝", status == 200 and resp.get("ok") is False
          and "确认" in resp.get("message", "") and "补卷" in resp.get("message", ""),
          json.dumps(resp, ensure_ascii=False)[:300])
    check("退回记录留痕", resp.get("entry", {}).get("status") == "试办退回",
          resp.get("entry", {}).get("status", ""))
    _, supps, _ = client.get("/api/evidence/supplements")
    check("补卷台账新增退回记录", len(supps["items"]) == 2
          and any(x["status"] == "试办退回" and x["申请人"] == COMPILER for x in supps["items"]),
          str([(x["申请号"], x["status"]) for x in supps["items"]]))

    print("\n== C. 批准首卷，生成完整证据包 ==")
    status, resp, _ = client.post(f"/api/evidence/volumes/{FIRST_VOLUME}/approve",
                                  {"operator": APPROVER})
    check("批准首卷 ok", status == 200 and resp.get("ok") is True,
          json.dumps(resp, ensure_ascii=False)[:300])
    approved = resp.get("entry", {})
    check("首卷状态已批准", approved.get("status") == "已批准"
          and approved.get("审批人") == APPROVER, approved.get("status", ""))
    check("证据包已生成（字节+sha256）", int(approved.get("包字节数", 0)) > 1000
          and len(approved.get("包sha256", "")) == 64,
          f"bytes={approved.get('包字节数')} sha={approved.get('包sha256')}")
    package_sha = approved["包sha256"]
    status, resp2, _ = client.post(f"/api/evidence/volumes/{FIRST_VOLUME}/approve",
                                   {"operator": APPROVER})
    check("重复批准幂等", resp2.get("ok") is True and resp2["entry"]["status"] == "已批准")

    print("\n== D. 模拟下载半途断开 ==")
    status, resp, _ = client.post("/api/evidence/downloads/1/interrupt", {"ratio": 0.5})
    check("中断动作 ok", status == 200 and resp.get("ok") is True,
          json.dumps(resp, ensure_ascii=False)[:300])
    brk = resp.get("entry", {})
    check("请求状态=下载中断", brk.get("status") == "下载中断", brk.get("status", ""))
    check("中断进度 50% 且有部分字节", brk.get("中断进度") == "50%"
          and 0 < int(brk.get("已取字节", 0)) < int(brk.get("总字节", 0)),
          json.dumps({k: brk.get(k) for k in ("中断进度", "已取字节", "总字节")},
                     ensure_ascii=False))
    check("中断记录的完整包 sha 与批准包一致", brk.get("包sha256") == package_sha,
          f"{brk.get('包sha256')} vs {package_sha}")
    partial_path = dl_dir / "first-volume.partial.zip"
    status, part_bytes, _ = client.download(
        "/api/evidence/downloads/1/content?partial=true", partial_path)
    check("断点部分文件可下载且长度匹配", status == 200
          and len(part_bytes) == int(brk["已取字节"]),
          f"status={status} len={len(part_bytes)} expected={brk.get('已取字节')}")
    status, _, _ = client.request("GET", "/api/evidence/downloads/1/content")
    check("未完成时完整包拒绝下载(409)", status == 409, f"status={status}")

    print("\n== E. 非原下载人凭首卷号重试被身份规则拒绝 ==")
    status, resp, _ = client.post("/api/evidence/downloads/retry-by-volume", {
        "卷号": FIRST_VOLUME, "请求人": "外人·李四",
    })
    check("外人重试被拒", status == 200 and resp.get("ok") is False
          and resp.get("forbidden") is True and "张长江" in resp.get("message", ""),
          json.dumps(resp, ensure_ascii=False)[:300])
    check("被拒后请求仍为下载中断", resp.get("entry", {}).get("status") == "下载中断",
          resp.get("entry", {}).get("status", ""))

    print("\n== F. 原下载人凭首卷号重试，取得完整文件并校验 ==")
    status, resp, _ = client.post("/api/evidence/downloads/retry-by-volume", {
        "卷号": FIRST_VOLUME, "请求人": COMPILER,
    })
    check("原下载人重试 ok", status == 200 and resp.get("ok") is True,
          json.dumps(resp, ensure_ascii=False)[:300])
    done = resp.get("entry", {})
    check("请求已完成且重试次数=1", done.get("status") == "已完成"
          and int(done.get("重试次数", 0)) == 1 and done.get("完成时间"),
          json.dumps({k: done.get(k) for k in ("status", "重试次数", "完成时间")},
                     ensure_ascii=False))
    check("完成包 sha 一致", done.get("包sha256") == package_sha)
    zip_path = dl_dir / "first-volume-EV-2025-W1-001.zip"
    status, zip_bytes, headers = client.download(
        "/api/evidence/downloads/1/content", zip_path)
    check("完整包下载 200", status == 200 and zip_path.exists(), f"status={status}")
    check("下载字节 sha256 与台账一致",
          hashlib.sha256(zip_bytes).hexdigest() == package_sha,
          hashlib.sha256(zip_bytes).hexdigest())
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        check("证据包包含五类卷宗材料", all(
            n in names for n in [
                "00_证据卷清单.json", "01_年度公报依据.txt", "02_实际采用观测.csv",
                "03_观测采纳回执.csv", "04_对应查验.json"]), str(names))
        bulletin_txt = zf.read("01_年度公报依据.txt").decode("utf-8")
        obs_csv = zf.read("02_实际采用观测.csv").decode("utf-8-sig")
        rcpt_csv = zf.read("03_观测采纳回执.csv").decode("utf-8-sig")
    check("公报依据含2025/长江流域/编制人",
          "2025" in bulletin_txt and "长江流域" in bulletin_txt and COMPILER in bulletin_txt,
          bulletin_txt[:120].replace("\n", " "))
    for code in ["OBS-W1-01", "OBS-W1-02", "OBS-W1-03"]:
        check(f"包内采用观测含 {code}", code in obs_csv)
    for code in ["HS-W1-01", "HS-W1-02", "HS-W1-03"]:
        check(f"包内采纳回执含 {code}", code in rcpt_csv)
    status, resp2, _ = client.post("/api/evidence/downloads/retry-by-volume",
                                   {"卷号": FIRST_VOLUME, "请求人": COMPILER})
    check("完成后再次重试幂等可查验", resp2.get("ok") is True
          and resp2["entry"]["status"] == "已完成")

    print("\n== G. 归期员确认 W1 迟报 ==")
    status, resp, _ = client.post("/api/evidence/reviews/1/confirm", {"operator": CLERK})
    check("确认复核 ok", status == 200 and resp.get("ok") is True,
          json.dumps(resp, ensure_ascii=False)[:300])
    confirmed_review = resp.get("entry", {})
    check("复核状态已确认且确认人=归期员",
          confirmed_review.get("status") == "已确认"
          and confirmed_review.get("确认人") == CLERK
          and confirmed_review.get("可办理") is False,
          json.dumps(confirmed_review, ensure_ascii=False)[:200])
    _, state2, _ = client.get("/api/evidence/state")
    late_obs = [o for o in state2["observations"] if o.get("关联迟报编号") == LATE_NO]
    late_rcpts = [r for r in state2["receipts"] if r.get("关联迟报编号") == LATE_NO]
    check("两条迟到观测改判供后续勘误",
          len(late_obs) == 2
          and all(o["采用结论"] == "迟报确认·供后续勘误" for o in late_obs),
          str([(o["观测编号"], o["采用结论"]) for o in late_obs]))
    check("两条迟报回执已确认并分类供后续勘误",
          len(late_rcpts) == 2
          and all(r["status"] == "已确认" and r["采纳结论"] == "供后续勘误"
                  for r in late_rcpts),
          str([(r["回执编号"], r["status"], r["采纳结论"]) for r in late_rcpts]))
    check("可办理归期复核清零", state2["summary"]["可办理归期复核数"] == 0)
    adopted_still = [o for o in state2["observations"]
                     if o.get("采用结论") == "原公报已采用"]
    check("原公报三条采用事实未被回改",
          len(adopted_still) == 3
          and {o["观测编号"] for o in adopted_still} ==
          {"OBS-W1-01", "OBS-W1-02", "OBS-W1-03"}
          and all(o["所属卷号"] == FIRST_VOLUME for o in adopted_still))
    status, resp, _ = client.post("/api/evidence/reviews/1/confirm", {"operator": CLERK})
    check("重复确认幂等", resp.get("ok") is True)

    print("\n== H. 另一人以同一迟报试办补卷（受理并承接） ==")
    status, resp, _ = client.post("/api/evidence/supplements", {
        "关联迟报编号": LATE_NO, "申请人": OTHER,
        "申请人角色": "立项办补卷经办人",
    })
    check("补卷受理 ok", status == 200 and resp.get("ok") is True,
          json.dumps(resp, ensure_ascii=False)[:400])
    supp = resp.get("entry", {})
    check("补卷号正确且已受理", supp.get("补卷号") == SUPPLEMENT_NO
          and supp.get("status") == "已受理" and supp.get("承接迟报") is True,
          json.dumps({k: supp.get(k) for k in ("补卷号", "status", "承接迟报", "申请人")},
                     ensure_ascii=False))
    supp_sha = supp.get("包sha256")
    status, resp_dup, _ = client.post("/api/evidence/supplements", {
        "关联迟报编号": LATE_NO, "申请人": "王重办",
    })
    check("同一迟报重复补卷被拒且指向已受理补卷",
          resp_dup.get("ok") is False and resp_dup.get("duplicate") is True
          and SUPPLEMENT_NO in resp_dup.get("message", ""),
          json.dumps(resp_dup, ensure_ascii=False)[:300])
    _, state3, _ = client.get("/api/evidence/state")
    late_rep = state3["late_reports"][0]
    check("迟报件承接方=补卷", late_rep.get("承接方") == "补卷"
          and late_rep.get("承接补卷号") == SUPPLEMENT_NO,
          json.dumps({k: late_rep.get(k) for k in ("承接方", "承接补卷号")},
                     ensure_ascii=False))
    late_obs2 = [o for o in state3["observations"] if o.get("关联迟报编号") == LATE_NO]
    late_rcpts2 = [r for r in state3["receipts"] if r.get("关联迟报编号") == LATE_NO]
    check("迟到观测转入补卷", all(o["入卷状态"] == "补卷入卷"
          and o["所属卷号"] == SUPPLEMENT_NO for o in late_obs2))
    check("迟到回执卷号指向补卷", all(r["卷号"] == SUPPLEMENT_NO for r in late_rcpts2))
    # 下载补卷包并校验
    supp_zip = dl_dir / "supplement-EV-2025-W1-BU-001.zip"
    supp_id = supp["id"]
    status, supp_bytes, _ = client.download(
        f"/api/evidence/supplements/{supp_id}/content", supp_zip)
    check("补卷包下载 200 且 sha 一致", status == 200
          and hashlib.sha256(supp_bytes).hexdigest() == supp_sha,
          f"status={status}")
    with zipfile.ZipFile(supp_zip) as zf:
        snames = zf.namelist()
        supp_csv = zf.read("01_W1迟到观测.csv").decode("utf-8-sig")
    check("补卷包含迟到观测与勘误清单",
          "00_补卷清单.json" in snames and "OBS-W1-L01" in supp_csv
          and "OBS-W1-L02" in supp_csv, str(snames))

    print("\n== I. 地下水监测办理回执核对：判定谁承接迟报 ==")
    status, rc, _ = client.get(
        "/api/groundwater/receipt-check?" + urlencode({"迟报编号": LATE_NO}))
    check("回执核对 200", status == 200, f"status={status}")
    verdict = rc["承接判定"]["承接方"]
    check("承接方判定为补卷", verdict.startswith("补卷 " + SUPPLEMENT_NO), verdict)
    check("判定结论同时点名重试与补卷",
          SUPPLEMENT_NO in rc["承接判定"]["判定结论"]
          and FIRST_VOLUME in rc["承接判定"]["判定结论"]
          and COMPILER in rc["承接判定"]["判定结论"],
          rc["承接判定"]["判定结论"])
    channels = {c["渠道"]: c for c in rc["渠道核对"]}
    retry_ch = channels["首卷重试"]
    supp_ch = channels["补卷"]
    check("首卷重试渠道不承接迟报且已完成",
          retry_ch["承接迟报"] is False and retry_ch["请求状态"] == "已完成"
          and retry_ch["重试次数"] == 1, json.dumps(retry_ch, ensure_ascii=False)[:300])
    check("补卷渠道承接迟报且经办人为另一人",
          supp_ch["承接迟报"] is True and supp_ch["补卷号"] == SUPPLEMENT_NO
          and supp_ch["申请人"] == OTHER and supp_ch["状态"] == "已受理",
          json.dumps(supp_ch, ensure_ascii=False)[:300])
    facts = rc["原公报三条采用事实"]
    check("原公报三条采用事实仍可核验",
          len(facts) == 3
          and {f["观测编号"] for f in facts} == {"OBS-W1-01", "OBS-W1-02", "OBS-W1-03"}
          and {f["采纳回执"] for f in facts} == {"HS-W1-01", "HS-W1-02", "HS-W1-03"}
          and all(f["所在卷号"] == FIRST_VOLUME for f in facts),
          json.dumps(facts, ensure_ascii=False)[:400])
    check("回执核对可核验性全部成立", all(rc["可核验性"].values()),
          json.dumps(rc["可核验性"], ensure_ascii=False))
    check("W2 未入卷", rc["W2状态"]["是否入卷"] is False
          and set(rc["W2状态"]["观测"]) == {"OBS-W2-01", "OBS-W2-02"},
          json.dumps(rc["W2状态"], ensure_ascii=False))

    print("\n== J. 地下水监测跨模块核对（已入卷/迟到/后续记录） ==")
    status, xc, _ = client.get("/api/groundwater/evidence-crosscheck")
    check("跨模块核对 200", status == 200)
    sm = xc["summary"]
    check("核对分类计数 3/2/2",
          sm["已入卷_原公报采用"] == 3 and sm["W1迟到"] == 2
          and sm["W2待确认未入卷"] == 2, json.dumps(sm, ensure_ascii=False))
    check("7 条卷宗观测均关联到地下水监测井档案",
          sm["关联到地下水监测档案的观测数"] == 7, str(sm))
    w101 = next(i for i in xc["items"] if i["观测编号"] == "OBS-W1-01")
    later_dates = [g["监测日期"] for g in w101["地下水监测后续记录"]]
    check("可与地下水监测后续记录核对（GW-TH001 有2026后续观测）",
          any(str(d).startswith("2026") for d in later_dates), str(later_dates))
    late_item = next(i for i in xc["items"] if i["观测编号"] == "OBS-W1-L01")
    check("迟到观测分类正确", "补卷承接" in late_item["核对分类"], late_item["核对分类"])
    w2item = next(i for i in xc["items"] if i["观测编号"] == "OBS-W2-01")
    check("W2 分类为待确认未入卷", "W2待确认" in w2item["核对分类"], w2item["核对分类"])

    print("\n== K. 年度公报与证据卷号码再次对应查验 ==")
    status, corr, _ = client.get(
        "/api/evidence/correspondence?" + urlencode(
            {"公报年份": "2025", "公报范围": "长江流域"}))
    check("对应查验 200 且一致", status == 200 and corr["对应一致"] is True,
          corr.get("查验结论", ""))
    check("公报档案指向 water_resource#1",
          len(corr["年度公报"]) == 1 and corr["年度公报"][0]["id"] == 1
          and corr["年度公报"][0]["编制人"] == COMPILER,
          json.dumps(corr["年度公报"], ensure_ascii=False))
    check("证据卷号对应首卷", corr["证据卷"][0]["卷号"] == FIRST_VOLUME
          and corr["证据卷"][0]["状态"] == "已批准")
    check("下载记录可再次对应",
          any(d["请求号"] == DOWNLOAD_NO and d["状态"] == "已完成"
              and d["重试次数"] == 1 for d in corr["下载记录"]),
          json.dumps(corr["下载记录"], ensure_ascii=False))
    check("补卷记录在对应链中",
          any(s["补卷号"] == SUPPLEMENT_NO and s["状态"] == "已受理"
              for s in corr["补卷记录"]))
    status, verify, _ = client.post("/api/evidence/correspondence/verify",
                                    {"operator": COMPILER})
    check("显式再次查验写审计", status == 200 and verify.get("对应一致") is True)
    _, audit, _ = client.get("/api/evidence/audit")
    actions = [e["动作"] for e in audit["items"]]
    for expected in ["批准首卷", "模拟下载半途断开", "凭首卷号重试下载",
                    "确认W1迟报", "受理补卷·承接迟报", "试办补卷（退回）", "再次对应查验"]:
        check(f"审计含『{expected}』", expected in actions, str(actions))

    print("\n== L. 卷宗观测/回执导出与既有 18 模块回归 ==")
    status, obs_json, _ = client.get(f"/api/evidence/volumes/{FIRST_VOLUME}/observations")
    check("首卷观测 JSON 3 条", status == 200 and len(obs_json["items"]) == 3)
    status, rcpt_json, _ = client.get(f"/api/evidence/volumes/{FIRST_VOLUME}/receipts")
    check("首卷回执 JSON 3 条", status == 200 and len(rcpt_json["items"]) == 3)
    status, csv_obs, _ = client.request(
        "GET", f"/api/evidence/volumes/{FIRST_VOLUME}/export?kind=observations", raw=True)
    check("观测 CSV 导出含三条编号", status == 200
          and all(code in csv_obs.decode("utf-8-sig")
                  for code in ["OBS-W1-01", "OBS-W1-02", "OBS-W1-03"]), f"status={status}")
    status, csv_rcpt, _ = client.request(
        "GET", f"/api/evidence/volumes/{FIRST_VOLUME}/export?kind=receipts", raw=True)
    check("回执 CSV 导出含三张回执", status == 200
          and all(code in csv_rcpt.decode("utf-8-sig")
                  for code in ["HS-W1-01", "HS-W1-02", "HS-W1-03"]), f"status={status}")
    status, wr, _ = client.get("/api/water_resource?size=200")
    check("既有水资源公报模块正常(8条)", status == 200 and wr["total"] == 8,
          f"status={status}")
    status, gw, _ = client.get("/api/groundwater_level?size=200")
    check("既有地下水监测模块正常(8条)", status == 200 and gw["total"] == 8,
          f"status={status}")
    status, cross, _ = client.get("/api/cross/groundwater")
    check("跨模块地下水链路正常", status == 200 and cross["summary"]["地下水观测总数"] == 8)
    status, health, _ = client.get("/api/health")
    check("健康检查 modules=18", health.get("modules") == 18, str(health))

    print("\n== M. 终态不变量总复核 ==")
    _, final_state, _ = client.get("/api/evidence/state")
    fi = final_state["invariants"]
    check("终态：三条采用事实仍可核验", fi["原公报三条采用事实仍可核验"])
    check("终态：首卷始终三条", fi["首卷始终只含W1三条采用观测"])
    check("终态：W2 未入卷", fi["W2未入卷"])
    check("终态：W1 复核已确认", fi["W1归期复核已确认"])
    final_rc = client.get(
        "/api/groundwater/receipt-check?" + urlencode({"迟报编号": LATE_NO})
    )[1]
    check("终态回执核对判定补卷承接",
          final_rc["承接判定"]["承接方"] == f"补卷 {SUPPLEMENT_NO}")


def main() -> int:
    parser = argparse.ArgumentParser(description="跨期公报证据卷场景验收")
    parser.add_argument("--base-url", default=None,
                        help="已运行服务地址；不传则在临时目录启动独立 uvicorn")
    parser.add_argument("--port", type=int, default=8019)
    parser.add_argument("--keep-workdir", action="store_true")
    args = parser.parse_args()

    workdir = Path(tempfile.mkdtemp(prefix="evidence-accept-"))
    dl_dir = workdir / "downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    proc = None
    client: Client
    if args.base_url:
        client = Client(args.base_url)
        print(f"使用已运行服务：{args.base_url}（下载产物目录 {dl_dir}）")
        if not wait_health(client):
            print(f"无法连接 {args.base_url}/api/health", file=sys.stderr)
            return 2
    else:
        proc = spawn_server(workdir, args.port)
        client = Client(f"http://127.0.0.1:{args.port}")
        print(f"启动临时服务 workdir={workdir} port={args.port}")
        if not wait_health(client):
            print("服务启动失败，日志尾部：", file=sys.stderr)
            try:
                print((workdir / "server.log").read_text()[-4000:], file=sys.stderr)
            except Exception:
                pass
            proc.terminate()
            return 2

    try:
        run_scenario(client, dl_dir)
    except Exception as exc:  # 脚本自身异常也要落报告
        import traceback
        traceback.print_exc()
        FAILURES.append(f"脚本异常：{exc!r}")
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            getattr(proc, "_log").close()
        if args.keep_workdir or args.base_url:
            print(f"\n产物与日志保留在：{workdir}")
        else:
            # 下载的 zip 已完成校验；保留下载目录便于人工查看，清理数据库临时目录
            print(f"\n下载产物保留在：{dl_dir}")

    print(f"\n==== 验收结果：{CHECKS - len(FAILURES)}/{CHECKS} 项通过 ====")
    if FAILURES:
        print("失败项：")
        for item in FAILURES:
            print(" -", item)
        return 1
    print("全部场景断言通过：首卷批准→中断→原下载人凭号重试→归期确认 W1 迟报→"
          "另一人补卷受理承接→回执核对判定→三条采用事实可核验→W2 未入卷。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
