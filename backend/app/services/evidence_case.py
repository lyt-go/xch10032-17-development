"""跨期公报证据卷领域服务。

业务规则集中在本文件（路由层只做参数搬运）：

1. 首卷 ``EV-2025-W1-001`` 批准后生成完整证据包（年度公报依据 + 实际采用的
   W1 三条观测 + 三张采纳回执 + 对应查验清单）。
2. 下载请求可「模拟半途断开」，原下载人（张长江）只能凭首卷号重试自己的请求，
   重试成功后取得与 sha256 一致的完整包。
3. 归期员确认 W1 迟报（``GR-2025-W1-01``）后，两条迟到观测及其回执由
   「迟到待复核」改判为「供后续勘误」；2025 公报已采用的三条事实与回执
   永不回改、始终可核验。
4. 另一人（立项办何立）以同一 W1 迟报试办补卷：复核未确认时退回；确认后
   受理并生成补卷 ``EV-2025-W1-BU-001``，由补卷唯一承接该迟报。
5. 地下水监测侧凭卷宗回执核对两条渠道：首卷重试只重取冻结的首卷，不承接
   迟报；补卷承接迟报并供后续勘误。W2 始终待确认、不得入正式卷。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from app.evidence_seed import (
    APPROVER,
    BULLETIN_ID,
    BULLETIN_SCOPE,
    BULLETIN_YEAR,
    COMPILER,
    DOWNLOAD_REQUEST_NO,
    FIRST_VOLUME_NO,
    LATE_REPORT_NO,
    PERIOD_CLERK,
    PERIOD_REVIEW_NO,
    SUPPLEMENT_CLERK,
    SUPPLEMENT_VOLUME_NO,
)
from app.evidence_store import evidence_store
from app.store import store

_BACKEND_DIR = Path(__file__).resolve().parents[2]
PACKAGE_DIR = Path(
    os.environ.get("EVIDENCE_PACKAGE_DIR", _BACKEND_DIR / "runtime" / "evidence" / "packages")
)

# 观测/回执导出列
OBSERVATION_COLUMNS = [
    "观测编号", "批次", "监测井号", "观测要素", "观测值", "单位",
    "地下水水位", "水温", "观测日期", "数据来源", "采用结论", "入卷状态",
    "所属卷号", "回执编号", "关联迟报编号", "备注",
]
RECEIPT_COLUMNS = [
    "回执编号", "观测编号", "批次", "卷号", "公报年份", "回执类型",
    "采纳结论", "出具方", "出具日期", "状态", "关联复核号", "关联迟报编号", "备注",
]


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _csv_bytes(columns: list[str], rows: list[dict[str, Any]]) -> bytes:
    output = io.StringIO()
    output.write("﻿")  # Excel 打开 UTF-8 CSV 时识别中文
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in (row.get(col, "") for col in columns)
        ])
    return output.getvalue().encode("utf-8")


def ok(message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": True, "message": message, **extra}


def fail(message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "message": message, **extra}


class EvidenceCaseService:
    """跨期公报证据卷用例服务：所有方法均返回可直接序列化的 dict。"""

    # ------------------------------------------------------------------
    # 目录与总览
    # ------------------------------------------------------------------

    def catalog(self) -> dict[str, Any]:
        return {
            "模块": "跨期公报证据卷",
            "说明": "水资源公报跨期证据卷：导出实际采用的观测和采纳回执，下载年度公报依据卷宗；"
                    "并与地下水监测核对已入卷观测与迟到观测。",
            "关键号码": {
                "公报档案": f"water_resource#{BULLETIN_ID}（{BULLETIN_YEAR}年{BULLETIN_SCOPE}，已发布）",
                "首卷号": FIRST_VOLUME_NO,
                "W1迟报编号": LATE_REPORT_NO,
                "归期复核号": PERIOD_REVIEW_NO,
                "首卷下载请求号": DOWNLOAD_REQUEST_NO,
                "早期补卷申请号": "SUP-EV-2025-W1-001",
                "补卷号_受理后": SUPPLEMENT_VOLUME_NO,
                "W2批次": "W2（待确认，禁止入正式公报证据卷）",
            },
            "角色": {
                "编制人_原下载人": COMPILER,
                "归期员": PERIOD_CLERK,
                "证据卷审批人": APPROVER,
                "立项办补卷经办人_另一人": SUPPLEMENT_CLERK,
            },
            "端点": {
                "全量态势": "GET /api/evidence/state",
                "批准首卷": f"POST /api/evidence/volumes/{{卷号}}/approve",
                "模拟下载中断": "POST /api/evidence/downloads/{请求id}/interrupt",
                "原下载人凭首卷号重试": "POST /api/evidence/downloads/retry-by-volume",
                "下载完整包": "GET /api/evidence/downloads/{请求id}/content",
                "归期员确认W1迟报": "POST /api/evidence/reviews/{复核id}/confirm",
                "另一人试办补卷": "POST /api/evidence/supplements",
                "地下水回执核对_承接判定": "GET /api/groundwater/receipt-check",
                "地下水已入卷_迟到核对": "GET /api/groundwater/evidence-crosscheck",
                "公报与卷号再次对应查验": "GET /api/evidence/correspondence",
                "卷宗观测导出": "GET /api/evidence/volumes/{卷号}/observations",
                "卷宗回执导出": "GET /api/evidence/volumes/{卷号}/receipts",
                "审计轨迹": "GET /api/evidence/audit",
            },
        }

    def state(self) -> dict[str, Any]:
        volumes = evidence_store.load("evidence_volume")
        reviews = evidence_store.load("period_review")
        downloads = evidence_store.load("evidence_download")
        supplements = evidence_store.load("evidence_supplement")
        observations = evidence_store.load("evidence_observation")
        receipts = evidence_store.load("adoption_receipt")
        late_reports = evidence_store.load("late_report")
        batches = evidence_store.load("evidence_batch")
        audit = evidence_store.load("evidence_audit")
        return {
            "catalog": self.catalog(),
            "volumes": volumes,
            "batches": batches,
            "observations": observations,
            "receipts": receipts,
            "late_reports": late_reports,
            "reviews": reviews,
            "downloads": downloads,
            "supplements": supplements,
            "audit": audit,
            "summary": self._summary(
                volumes, batches, observations, receipts, reviews, downloads, supplements
            ),
            "invariants": self.invariants(),
        }

    def _summary(self, volumes, batches, observations, receipts, reviews, downloads, supplements):
        first = next((v for v in volumes if v.get("卷号") == FIRST_VOLUME_NO), {})
        w1_adopted = [o for o in observations if o.get("批次") == "W1"
                      and o.get("采用结论") == "原公报已采用"]
        w1_late = [o for o in observations if o.get("关联迟报编号") == LATE_REPORT_NO]
        w2 = [o for o in observations if o.get("批次") == "W2"]
        pending_reviews = [r for r in reviews if r.get("status") == "待确认"]
        accepted_supplements = [s for s in supplements if s.get("status") == "已受理"]
        return {
            "首卷号": first.get("卷号"),
            "首卷状态": first.get("status"),
            "首卷采用观测数": len(w1_adopted),
            "W1三条采用事实": [o.get("观测编号") for o in w1_adopted],
            "W1迟到观测数": len(w1_late),
            "W2观测数_均未入卷": len(w2),
            "可办理归期复核数": len(pending_reviews),
            "待确认复核号": [r.get("复核号") for r in pending_reviews],
            "下载请求状态": [
                {"请求号": d.get("请求号"), "请求人": d.get("请求人"),
                 "状态": d.get("status"), "重试次数": d.get("重试次数")}
                for d in downloads
            ],
            "已受理补卷": [
                {"补卷号": s.get("补卷号"), "申请人": s.get("申请人"),
                 "关联迟报": s.get("关联迟报编号")}
                for s in accepted_supplements
            ],
            "回执分类计数": {
                "原公报已采用": sum(1 for r in receipts if r.get("采纳结论") == "原公报已采用"),
                "供后续勘误": sum(1 for r in receipts if r.get("采纳结论") == "供后续勘误"),
                "迟报待复核": sum(1 for r in receipts if r.get("采纳结论") == "迟报待复核"),
            },
        }

    def invariants(self) -> dict[str, Any]:
        observations = evidence_store.load("evidence_observation")
        receipts = evidence_store.load("adoption_receipt")
        volumes = evidence_store.load("evidence_volume")
        reviews = evidence_store.load("period_review")
        first = next((v for v in volumes if v.get("卷号") == FIRST_VOLUME_NO), None)
        adopted = [o for o in observations if o.get("采用结论") == "原公报已采用"]
        w2 = [o for o in observations if o.get("批次") == "W2"]
        first_receipts = [r for r in receipts if r.get("卷号") == FIRST_VOLUME_NO]
        pending = [r for r in reviews if r.get("status") == "待确认" and r.get("复核号") == PERIOD_REVIEW_NO]
        return {
            "原公报三条采用事实仍可核验": (
                len(adopted) == 3
                and all(o.get("回执编号") for o in adopted)
                and len(first_receipts) == 3
                and first is not None
                and set(first.get("入卷观测编号", [])) == {o["观测编号"] for o in adopted}
            ),
            "首卷始终只含W1三条采用观测": (
                first is not None
                and len(first.get("入卷观测编号", [])) == 3
            ),
            "W2未入卷": all(o.get("入卷状态") == "未入卷" for o in w2)
            and not any(FIRST_VOLUME_NO in (o.get("所属卷号") or "") for o in w2),
            "W1归期复核初始保留一项可办理": len(pending) == 1,
            "W1归期复核已确认": any(
                r.get("复核号") == PERIOD_REVIEW_NO and r.get("status") == "已确认"
                for r in reviews
            ),
        }

    # ------------------------------------------------------------------
    # 台账查找与审计
    # ------------------------------------------------------------------

    @staticmethod
    def _find(collection: str, code_field: str, code: str) -> dict[str, Any] | None:
        return next(
            (row for row in evidence_store.load(collection) if row.get(code_field) == code),
            None,
        )

    def _audit(self, action: str, operator: str, target_type: str, target_no: str,
               result: str, detail: str) -> None:
        with evidence_store.edit("evidence_audit") as audit:
            event = {
                "id": max((int(e.get("id", 0)) for e in audit), default=0) + 1,
                "时间": now_text(),
                "动作": action,
                "操作人": operator,
                "对象类型": target_type,
                "对象号": target_no,
                "结果": result,
                "说明": detail,
            }
            audit.append(event)

    def list_audit(self) -> list[dict[str, Any]]:
        return evidence_store.load("evidence_audit")

    # ------------------------------------------------------------------
    # 证据包生成
    # ------------------------------------------------------------------

    def _bulletin_row(self, bulletin_id: int | None) -> dict[str, Any]:
        rows = store.rows("water_resource")
        if bulletin_id is not None:
            row = next((r for r in rows if int(r.get("id", 0)) == int(bulletin_id)), None)
            if row:
                return row
        return next(
            (r for r in rows if r.get("公报年份") == BULLETIN_YEAR
             and r.get("公报范围") == BULLETIN_SCOPE),
            {},
        )

    def _observations_for_volume(self, volume: dict[str, Any]) -> list[dict[str, Any]]:
        obs_ids = set(volume.get("入卷观测编号", []))
        rows = evidence_store.load("evidence_observation")
        if obs_ids:
            return [o for o in rows if o.get("观测编号") in obs_ids]
        return [o for o in rows if o.get("所属卷号") == volume.get("卷号")]

    def _receipts_for_volume(self, volume: dict[str, Any]) -> list[dict[str, Any]]:
        receipt_ids = set(volume.get("回执编号", []))
        rows = evidence_store.load("adoption_receipt")
        if receipt_ids:
            return [r for r in rows if r.get("回执编号") in receipt_ids]
        return [r for r in rows if r.get("卷号") == volume.get("卷号")]

    def _write_zip_package(
        self,
        file_stem: str,
        files: list[tuple[str, bytes]],
        display_name: str,
    ) -> dict[str, Any]:
        PACKAGE_DIR.mkdir(parents=True, exist_ok=True)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, data in files:
                zf.writestr(name, data)
        data = buffer.getvalue()
        file_name = f"{file_stem}.zip"
        path = PACKAGE_DIR / file_name
        path.write_bytes(data)
        return {
            "包文件名": file_name,
            "下载文件名_中文": display_name,
            "包字节数": len(data),
            "包sha256": hashlib.sha256(data).hexdigest(),
            "zip条目": [name for name, _ in files],
            "路径": str(path),
        }

    def _build_first_volume_package(self, volume: dict[str, Any]) -> dict[str, Any]:
        observations = self._observations_for_volume(volume)
        receipts = self._receipts_for_volume(volume)
        bulletin = self._bulletin_row(volume.get("公报档案id"))
        manifest = {
            "证据卷号": volume.get("卷号"),
            "卷别": volume.get("卷别"),
            "卷宗类型": volume.get("卷宗类型"),
            "名称": volume.get("名称"),
            "公报年份": volume.get("公报年份"),
            "公报范围": volume.get("公报范围"),
            "公报档案id": volume.get("公报档案id"),
            "编制人": volume.get("编制人"),
            "批准人": volume.get("审批人"),
            "批准时间": volume.get("批准时间"),
            "生成时间": now_text(),
            "实际采用观测": [o.get("观测编号") for o in observations],
            "采纳回执": [r.get("回执编号") for r in receipts],
            "分类说明": "本包仅含2025公报发布时实际采用的W1三条观测及其回执；"
                       "W1迟到资料不在本首卷内，W2未确认不得入卷。",
        }
        bulletin_text = (
            "年度公报依据（下载年度公报所依据的卷宗材料）\n"
            f"公报档案ID：{bulletin.get('id', volume.get('公报档案id'))}\n"
            f"公报年份：{bulletin.get('公报年份', volume.get('公报年份'))}\n"
            f"公报范围：{bulletin.get('公报范围', volume.get('公报范围'))}\n"
            f"状态：{bulletin.get('status', '')}\n"
            f"水资源量：{bulletin.get('水资源量', '')}\n"
            f"用水量：{bulletin.get('用水量', '')}\n"
            f"水质状况：{bulletin.get('水质状况', '')}\n"
            f"编制人：{bulletin.get('编制人', volume.get('编制人'))}\n"
            f"编制日期：{bulletin.get('编制日期', '')}\n"
            f"备注：{bulletin.get('备注说明', '')}\n"
            f"对应证据卷号：{volume.get('卷号')}\n"
        ).encode("utf-8")
        correspondence = {
            "公报": {
                "id": bulletin.get("id"),
                "公报年份": bulletin.get("公报年份"),
                "公报范围": bulletin.get("公报范围"),
                "status": bulletin.get("status"),
                "编制人": bulletin.get("编制人"),
            },
            "证据卷": {
                "卷号": volume.get("卷号"),
                "卷别": volume.get("卷别"),
                "状态": volume.get("status"),
                "批准人": volume.get("审批人"),
            },
            "对应一致": (
                str(bulletin.get("公报年份")) == str(volume.get("公报年份"))
                and bulletin.get("公报范围") == volume.get("公报范围")
            ),
            "查验方式": "凭公报档案ID/年份/范围与卷号互相检索，并用包内 sha256 校验完整包。",
        }
        readme = (
            "跨期公报证据卷·首卷完整包\n"
            f"卷号：{volume.get('卷号')}\n"
            "00_证据卷清单.json      卷宗清单与采用/回执索引\n"
            "01_年度公报依据.txt      2025年度长江流域水资源公报依据\n"
            "02_实际采用观测.csv      公报发布时实际采用的 W1 三条观测\n"
            "03_观测采纳回执.csv      三条观测采纳回执（原公报已采用）\n"
            "04_对应查验.json         年度公报与证据卷号码对应关系\n"
        ).encode("utf-8")
        return self._write_zip_package(
            file_stem=volume["卷号"].replace("/", "-"),
            display_name=f"跨期证据卷首卷_{volume['卷号']}.zip",
            files=[
                ("00_证据卷清单.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")),
                ("01_年度公报依据.txt", bulletin_text),
                ("02_实际采用观测.csv", _csv_bytes(OBSERVATION_COLUMNS, observations)),
                ("03_观测采纳回执.csv", _csv_bytes(RECEIPT_COLUMNS, receipts)),
                ("04_对应查验.json", json.dumps(correspondence, ensure_ascii=False, indent=2).encode("utf-8")),
                ("README.txt", readme),
            ],
        )

    def _build_supplement_package(self, supplement: dict[str, Any]) -> dict[str, Any]:
        late_no = supplement.get("关联迟报编号")
        observations = [
            o for o in evidence_store.load("evidence_observation")
            if o.get("关联迟报编号") == late_no
        ]
        receipts = [
            r for r in evidence_store.load("adoption_receipt")
            if r.get("关联迟报编号") == late_no
        ]
        manifest = {
            "补卷号": supplement.get("补卷号"),
            "申请号": supplement.get("申请号"),
            "关联首卷号": supplement.get("关联首卷号"),
            "关联迟报编号": late_no,
            "批次": supplement.get("批次"),
            "申请人": supplement.get("申请人"),
            "申请单位": supplement.get("申请单位"),
            "受理时间": supplement.get("受理时间"),
            "承接结论": "本补卷唯一承接 W1 同一迟报资料；迟到观测回执分类为『供后续勘误』，"
                       "供2025公报后续勘误使用，不改动首卷三条采用事实。",
            "迟到观测": [o.get("观测编号") for o in observations],
            "勘误回执": [r.get("回执编号") for r in receipts],
        }
        readme = (
            "跨期公报证据卷·补卷（迟报承接卷）\n"
            f"补卷号：{supplement.get('补卷号')}\n"
            f"关联迟报：{late_no}\n"
            "00_补卷清单.json          补卷受理与承接结论\n"
            "01_W1迟到观测.csv         归期确认后的迟到观测（供后续勘误）\n"
            "02_迟报采纳回执.csv       回执改判『供后续勘误』\n"
        ).encode("utf-8")
        return self._write_zip_package(
            file_stem=supplement["补卷号"].replace("/", "-"),
            display_name=f"跨期证据补卷_{supplement['补卷号']}.zip",
            files=[
                ("00_补卷清单.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")),
                ("01_W1迟到观测.csv", _csv_bytes(OBSERVATION_COLUMNS, observations)),
                ("02_迟报采纳回执.csv", _csv_bytes(RECEIPT_COLUMNS, receipts)),
                ("README.txt", readme),
            ],
        )

    # ------------------------------------------------------------------
    # 首卷批准
    # ------------------------------------------------------------------

    def approve_volume(self, volume_ref: str | int, operator: str | None = None,
                       remark: str | None = None) -> dict[str, Any]:
        volume = self._resolve_volume(volume_ref)
        if volume is None:
            return fail(f"证据卷 {volume_ref} 不存在")
        if volume.get("status") == "已批准" and volume.get("包sha256"):
            return ok(
                f"首卷 {volume['卷号']} 已批准，完整证据包已生成，可直接下载/重试查验。",
                entry=volume, package=self._package_meta(volume),
            )
        operator_name = (operator or "").strip() or APPROVER
        approved_at = now_text()

        # 先落批准状态，再据此生成证据包，保证包内清单/对应查验反映「已批准」事实。
        with evidence_store.edit("evidence_volume") as volumes:
            target = next(v for v in volumes if v["id"] == volume["id"])
            target["status"] = "已批准"
            target["pending"] = False
            target["审批人"] = operator_name
            target["批准时间"] = approved_at
            if remark:
                target["备注"] = f"{target.get('备注', '')}；批准备注：{remark}"
        volume = self._resolve_volume(volume["卷号"])
        package = self._build_first_volume_package(volume)
        with evidence_store.edit("evidence_volume") as volumes:
            target = next(v for v in volumes if v["id"] == volume["id"])
            target["包文件名"] = package["包文件名"]
            target["包字节数"] = package["包字节数"]
            target["包sha256"] = package["包sha256"]
            target["生成时间"] = now_text()
        self._audit(
            "批准首卷", operator_name, "证据卷", volume["卷号"], "已批准",
            f"首卷批准并生成完整证据包 {package['包文件名']}（{package['包字节数']} 字节，"
            f"sha256={package['包sha256'][:16]}…）。",
        )
        updated = self._resolve_volume(volume["卷号"])
        return ok(
            f"首卷 {volume['卷号']} 已批准，实际采用的 W1 三条观测、采纳回执与年度公报依据已打包。",
            entry=updated, package=self._package_meta(updated),
        )

    @staticmethod
    def _package_meta(volume: dict[str, Any]) -> dict[str, Any]:
        return {
            "包文件名": volume.get("包文件名", ""),
            "包字节数": volume.get("包字节数", 0),
            "包sha256": volume.get("包sha256", ""),
            "生成时间": volume.get("生成时间", ""),
        }

    def _resolve_volume(self, volume_ref: str | int) -> dict[str, Any] | None:
        volumes = evidence_store.load("evidence_volume")
        if isinstance(volume_ref, int) or str(volume_ref).isdigit():
            return next((v for v in volumes if v["id"] == int(volume_ref)), None)
        return next((v for v in volumes if v.get("卷号") == str(volume_ref)), None)

    # ------------------------------------------------------------------
    # 下载请求：发起 / 模拟中断 / 凭首卷号重试 / 取文件
    # ------------------------------------------------------------------

    def create_download(self, values: dict[str, Any]) -> dict[str, Any]:
        volume_no = str(values.get("卷号") or "").strip()
        requester = str(values.get("请求人") or "").strip()
        if not volume_no or not requester:
            return fail("发起下载必须提供『卷号』和『请求人』")
        volume = self._resolve_volume(volume_no)
        if volume is None:
            return fail(f"证据卷 {volume_no} 不存在")
        if volume.get("status") != "已批准":
            return fail(f"证据卷 {volume_no} 尚未批准，不能下载；请先批准首卷")
        with evidence_store.edit("evidence_download") as downloads:
            new_id = max((int(d.get("id", 0)) for d in downloads), default=0) + 1
            request_no = f"DL-{volume_no}-{new_id:03d}"
            record = {
                "id": new_id,
                "status": "已发起",
                "pending": True,
                "abnormal": False,
                "请求号": request_no,
                "卷号": volume_no,
                "请求人": requester,
                "请求人角色": str(values.get("请求人角色") or "下载人"),
                "发起时间": now_text(),
                "重试次数": 0,
                "总字节": 0,
                "已取字节": 0,
                "中断进度": "",
                "中断时间": "",
                "错误信息": "",
                "完成时间": "",
                "包文件名": volume.get("包文件名", ""),
                "包字节数": volume.get("包字节数", 0),
                "包sha256": volume.get("包sha256", ""),
                "断点文件": "",
                "备注": str(values.get("备注") or ""),
            }
            downloads.append(record)
        self._audit("发起证据卷下载", requester, "下载请求", request_no, "已发起",
                    f"请求下载 {volume_no} 完整证据包。")
        return ok("下载请求已发起", entry=record, content_url=self._content_url(new_id))

    def _resolve_download(
        self,
        request_id: int | str | None = None,
        request_no: str | None = None,
        volume_no: str | None = None,
    ) -> dict[str, Any] | None:
        downloads = evidence_store.load("evidence_download")
        if request_id is not None:
            if str(request_id).isdigit():
                found = next((d for d in downloads if d["id"] == int(request_id)), None)
                if found:
                    return found
            found = next((d for d in downloads if d.get("请求号") == str(request_id)), None)
            if found:
                return found
        if request_no:
            found = next((d for d in downloads if d.get("请求号") == request_no), None)
            if found:
                return found
        if volume_no:
            matched = [d for d in downloads if d.get("卷号") == volume_no]
            if matched:
                return matched[-1]
        return None

    @staticmethod
    def _content_url(request_id: int) -> str:
        return f"/api/evidence/downloads/{request_id}/content"

    def interrupt_download(
        self,
        request_id: int | str | None = None,
        request_no: str | None = None,
        volume_no: str | None = None,
        ratio: float = 0.5,
        operator: str | None = None,
    ) -> dict[str, Any]:
        ratio = min(max(float(ratio or 0.5), 0.05), 0.95)
        request = self._resolve_download(request_id, request_no, volume_no)
        if request is None:
            return fail("未找到对应的证据卷下载请求")
        volume = self._resolve_volume(request["卷号"])
        if volume is None:
            return fail(f"下载请求关联的证据卷 {request['卷号']} 不存在")
        if volume.get("status") != "已批准" or not volume.get("包sha256"):
            return fail(f"首卷 {request['卷号']} 尚未批准或证据包未生成，无法模拟下载")
        package_path = PACKAGE_DIR / volume["包文件名"]
        if not package_path.exists():
            package = self._build_first_volume_package(volume)
            with evidence_store.edit("evidence_volume") as volumes:
                target = next(v for v in volumes if v["id"] == volume["id"])
                target.update({k: package[k] for k in ("包文件名", "包字节数", "包sha256")})
            package_path = PACKAGE_DIR / package["包文件名"]
        full = package_path.read_bytes()
        cut = max(1, int(len(full) * ratio))
        partial_name = f"{request['请求号']}.partial.zip"
        (PACKAGE_DIR / partial_name).write_bytes(full[:cut])

        with evidence_store.edit("evidence_download") as downloads:
            target = next(d for d in downloads if d["id"] == request["id"])
            target["status"] = "下载中断"
            target["pending"] = True
            target["总字节"] = len(full)
            target["已取字节"] = cut
            target["中断进度"] = f"{int(ratio * 100)}%"
            target["中断时间"] = now_text()
            target["错误信息"] = (
                f"下载连接传输至 {int(ratio * 100)}% 时半途断开（模拟），完整文件未取到"
            )
            target["断点文件"] = partial_name
            target["包文件名"] = volume["包文件名"]
            target["包字节数"] = len(full)
            target["包sha256"] = hashlib.sha256(full).hexdigest()
            record = dict(target)
        actor = (operator or "").strip() or request.get("请求人", COMPILER)
        self._audit(
            "模拟下载半途断开", actor, "下载请求", request["请求号"], "下载中断",
            f"首卷 {request['卷号']} 下载至 {int(ratio * 100)}%（{cut}/{len(full)} 字节）断开，"
            f"断点文件 {partial_name}；原下载人可凭首卷号重试。",
        )
        return ok(
            f"已模拟下载半途断开：{request['请求号']} 在 {int(ratio * 100)}% 处中断，未取得完整文件。",
            entry=record,
            retry_hint=f"原下载人「{record['请求人']}」凭首卷号 {record['卷号']} 调用重试接口",
        )

    def retry_download(
        self,
        request_id: int | str | None = None,
        request_no: str | None = None,
        volume_no: str | None = None,
        requester: str | None = None,
        operator: str | None = None,
    ) -> dict[str, Any]:
        request = self._resolve_download(request_id, request_no, volume_no)
        if request is None:
            return fail("未找到可重试的下载请求；请提供首卷号、请求号或请求 id")
        expected_requester = request.get("请求人", "")
        explicit = (requester or operator or "").strip()
        # 显式指定了重试人且与原下载人不一致时拒绝（未指定则视为原下载人本人操作）。
        if explicit and explicit != expected_requester:
            return fail(
                f"仅原下载人「{expected_requester}」可凭首卷号 {request['卷号']} 重试该请求；"
                f"当前操作人「{explicit}」无权承接此重试。",
                entry=request,
                forbidden=True,
            )
        volume = self._resolve_volume(request["卷号"])
        if volume is None:
            return fail(f"关联证据卷 {request['卷号']} 不存在")
        if volume.get("status") != "已批准":
            return fail(f"首卷 {request['卷号']} 尚未批准，不能重试下载")

        if request.get("status") == "已完成" and request.get("包sha256"):
            return ok(
                f"下载请求 {request['请求号']} 已完成，完整文件可凭首卷号再次下载查验。",
                entry=request, content_url=self._content_url(request["id"]),
                package=self._package_meta(request),
            )

        package_path = PACKAGE_DIR / (volume.get("包文件名") or "")
        if not volume.get("包sha256") or not package_path.exists():
            package = self._build_first_volume_package(volume)
            with evidence_store.edit("evidence_volume") as volumes:
                target_v = next(v for v in volumes if v["id"] == volume["id"])
                target_v.update({k: package[k] for k in ("包文件名", "包字节数", "包sha256")})
            package_path = PACKAGE_DIR / package["包文件名"]
        data = package_path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()

        with evidence_store.edit("evidence_download") as downloads:
            target = next(d for d in downloads if d["id"] == request["id"])
            target["status"] = "已完成"
            target["pending"] = False
            target["重试次数"] = int(target.get("重试次数", 0)) + 1
            target["总字节"] = len(data)
            target["已取字节"] = len(data)
            target["中断进度"] = "100%"
            target["完成时间"] = now_text()
            target["错误信息"] = ""
            target["包文件名"] = volume.get("包文件名") or package_path.name
            target["包字节数"] = len(data)
            target["包sha256"] = digest
            record = dict(target)
        actor = explicit or expected_requester
        self._audit(
            "凭首卷号重试下载", actor, "下载请求", request["请求号"], "已完成",
            f"原下载人凭首卷号 {request['卷号']} 第 {record['重试次数']} 次重试成功，"
            f"取得完整证据包 {record['包文件名']}（{len(data)} 字节，sha256={digest[:16]}…）。",
        )
        return ok(
            f"原下载人「{actor}」凭首卷号 {request['卷号']} 重试成功，已取到完整证据文件。",
            entry=record, content_url=self._content_url(record["id"]),
            package={"包文件名": record["包文件名"], "包字节数": len(data), "包sha256": digest},
        )

    def content_file(self, request_id: int, partial: bool = False) -> tuple[Path, str, str, dict[str, str]]:
        """返回 (文件路径, 下载文件名, media_type, 额外响应头)。"""
        request = next(
            (d for d in evidence_store.load("evidence_download") if d["id"] == request_id),
            None,
        )
        if request is None:
            raise FileNotFoundError(f"下载请求 {request_id} 不存在")
        if partial and request.get("断点文件"):
            path = PACKAGE_DIR / request["断点文件"]
            if path.exists():
                status_token = {
                    "已发起": "requested",
                    "下载中": "downloading",
                    "下载中断": "interrupted",
                    "已完成": "completed",
                }.get(request.get("status"), "unknown")
                headers = {
                    "X-Evidence-Request-No": request["请求号"],
                    "X-Evidence-Volume-No": request["卷号"],
                    "X-Download-Status": status_token,
                }
                return path, request["断点文件"], "application/zip", headers
        if request.get("status") != "已完成":
            raise PermissionError(f"下载请求 {request['请求号']} 尚未完成，完整文件不可取")
        path = PACKAGE_DIR / request.get("包文件名", "")
        if not path.exists():
            raise FileNotFoundError(f"完整包文件缺失：{request.get('包文件名')}")
        headers = {
            "X-Evidence-Request-No": request["请求号"],
            "X-Evidence-Volume-No": request["卷号"],
            "X-Package-Sha256": request.get("包sha256", ""),
        }
        return path, request.get("包文件名", path.name), "application/zip", headers

    # ------------------------------------------------------------------
    # 归期复核：归期员确认 W1 迟报
    # ------------------------------------------------------------------

    def confirm_review(self, review_ref: int | str, operator: str | None = None,
                       conclusion: str | None = None) -> dict[str, Any]:
        review = self._resolve_review(review_ref)
        if review is None:
            return fail(f"归期复核 {review_ref} 不存在")
        if review.get("status") == "已确认":
            return ok(
                f"归期复核 {review['复核号']} 已确认（确认人 {review.get('确认人')}），"
                "W1 迟到观测已区分为『供后续勘误』。",
                entry=review, classification=self._classification(),
            )
        late_no = review.get("迟报编号")
        operator_name = (operator or "").strip() or review.get("提交人") or PERIOD_CLERK
        conclusion_text = (conclusion or "").strip() or (
            "确认 W1 资料为公报发布后的迟到资料，迟报成立，归期2025年度W1期；"
            "不改变2025公报发布时已采用的 W1 三条观测事实，迟到观测转补卷承接、"
            "分类为供后续勘误。"
        )
        now = now_text()

        with evidence_store.edit("period_review") as reviews:
            target = next(r for r in reviews if r["id"] == review["id"])
            target["status"] = "已确认"
            target["pending"] = False
            target["可办理"] = False
            target["确认人"] = operator_name
            target["确认时间"] = now
            target["复核结论"] = conclusion_text

        with evidence_store.edit("late_report") as late_reports:
            target_late = next((r for r in late_reports if r.get("迟报编号") == late_no), None)
            if target_late is not None:
                target_late["status"] = "已确认迟报"
                target_late["确认时间"] = now

        linked_ids = set()
        late = self._find("late_report", "迟报编号", late_no) if late_no else None
        if late:
            linked_ids = set(late.get("观测编号", []))
        with evidence_store.edit("evidence_observation") as observations:
            for obs in observations:
                if obs.get("关联迟报编号") == late_no or obs.get("观测编号") in linked_ids:
                    obs["status"] = "迟报已确认"
                    obs["采用结论"] = "迟报确认·供后续勘误"
        with evidence_store.edit("adoption_receipt") as receipts:
            for receipt in receipts:
                if receipt.get("关联复核号") == review.get("复核号") or receipt.get("关联迟报编号") == late_no:
                    receipt["status"] = "已确认"
                    receipt["采纳结论"] = "供后续勘误"

        self._audit(
            "确认W1迟报", operator_name, "归期复核", review["复核号"], "已确认",
            f"归期员确认 {late_no} 为 W1 迟报并归期2025-W1；两条迟到观测及回执改判"
            "『供后续勘误』，原公报三条采用事实保持不变。",
        )
        updated = self._resolve_review(review["复核号"])
        return ok(
            f"归期员 {operator_name} 已确认 W1 迟报（{review['复核号']}）；"
            "回执已区分『原公报已采用』三条与『供后续勘误』两条。",
            entry=updated, classification=self._classification(),
        )

    def _resolve_review(self, review_ref: int | str) -> dict[str, Any] | None:
        reviews = evidence_store.load("period_review")
        if str(review_ref).isdigit():
            return next((r for r in reviews if r["id"] == int(review_ref)), None)
        return next(
            (r for r in reviews if r.get("复核号") == str(review_ref)
             or r.get("名称") == str(review_ref)),
            None,
        )

    def _classification(self) -> dict[str, Any]:
        receipts = evidence_store.load("adoption_receipt")
        observations = evidence_store.load("evidence_observation")
        return {
            "原公报已采用": [
                {"观测编号": o.get("观测编号"), "回执编号": o.get("回执编号"),
                 "卷号": o.get("所属卷号"), "监测井号": o.get("监测井号")}
                for o in observations if o.get("采用结论") == "原公报已采用"
            ],
            "供后续勘误": [
                {"观测编号": o.get("观测编号"), "回执编号": o.get("回执编号"),
                 "监测井号": o.get("监测井号"), "入卷状态": o.get("入卷状态")}
                for o in observations if o.get("采用结论") == "迟报确认·供后续勘误"
            ],
            "W2待确认未入卷": [
                {"观测编号": o.get("观测编号"), "监测井号": o.get("监测井号")}
                for o in observations if o.get("批次") == "W2"
            ],
            "回执计数": {
                "原公报已采用": sum(1 for r in receipts if r.get("采纳结论") == "原公报已采用"),
                "供后续勘误": sum(1 for r in receipts if r.get("采纳结论") == "供后续勘误"),
                "迟报待复核": sum(1 for r in receipts if r.get("采纳结论") == "迟报待复核"),
            },
        }

    # ------------------------------------------------------------------
    # 补卷立项：另一人以同一迟报试办
    # ------------------------------------------------------------------

    def apply_supplement(self, values: dict[str, Any]) -> dict[str, Any]:
        late_no = str(values.get("关联迟报编号") or values.get("迟报编号") or "").strip()
        applicant = str(values.get("申请人") or "").strip()
        if not late_no or not applicant:
            return fail("试办补卷必须提供『关联迟报编号』和『申请人』")
        late = self._find("late_report", "迟报编号", late_no)
        if late is None:
            return fail(f"迟报资料 {late_no} 不存在，不能据此试办补卷")
        review = next(
            (r for r in evidence_store.load("period_review")
             if r.get("复核号") == late.get("复核号") or r.get("迟报编号") == late_no),
            None,
        )
        accepted = [
            s for s in evidence_store.load("evidence_supplement")
            if s.get("关联迟报编号") == late_no and s.get("status") == "已受理"
        ]
        if accepted:
            existing = accepted[0]
            return fail(
                f"同一迟报 {late_no} 已由补卷 {existing.get('补卷号')}（申请人 "
                f"{existing.get('申请人')}）承接，不得重复立项；首卷重试不承接迟报。",
                entry=existing, duplicate=True,
            )

        confirmed = bool(review and review.get("status") == "已确认")
        with evidence_store.edit("evidence_supplement") as supplements:
            new_id = max((int(s.get("id", 0)) for s in supplements), default=0) + 1
            apply_no = f"SUP-EV-{late.get('公报年份', BULLETIN_YEAR)}-W1-{new_id:03d}"
            record: dict[str, Any] = {
                "id": new_id,
                "申请号": apply_no,
                "补卷号": "",
                "关联迟报编号": late_no,
                "批次": late.get("批次", "W1"),
                "关联首卷号": FIRST_VOLUME_NO,
                "申请单位": str(values.get("申请单位") or "立项办"),
                "申请人": applicant,
                "申请人角色": str(values.get("申请人角色") or "立项办补卷经办人"),
                "申请时间": now_text(),
                "承接迟报": False,
                "受理结论": "",
                "受理时间": "",
                "包文件名": "",
                "包字节数": 0,
                "包sha256": "",
                "备注": str(values.get("备注") or ""),
            }
            if not confirmed:
                record.update({
                    "status": "试办退回",
                    "pending": True,
                    "abnormal": False,
                    "退回原因": (
                        f"关联归期复核 {review.get('复核号') if review else '（缺失）'} "
                        "尚未确认，迟报归属未锁定；确认前不得受理补卷。"
                    ),
                })
                supplements.append(record)
            else:
                volume_no = SUPPLEMENT_VOLUME_NO
                if any(s.get("补卷号") == volume_no for s in supplements):
                    volume_no = f"EV-{late.get('公报年份', BULLETIN_YEAR)}-W1-BU-{new_id:03d}"
                record.update({
                    "status": "已受理",
                    "pending": False,
                    "abnormal": False,
                    "补卷号": volume_no,
                    "承接迟报": True,
                    "受理结论": (
                        f"补卷 {volume_no} 受理：由本补卷唯一承接 W1 同一迟报 {late_no}；"
                        "迟到观测凭回执改判『供后续勘误』，供2025公报后续勘误，"
                        "不改动首卷三条采用事实，W2 仍不入卷。"
                    ),
                    "受理时间": now_text(),
                })
                supplements.append(record)

        if not confirmed:
            self._audit(
                "试办补卷（退回）", applicant, "补卷申请", apply_no, "试办退回",
                f"申请人 {applicant} 以同一迟报 {late_no} 试办补卷，但归期复核未确认，退回。",
            )
            return fail(
                f"补卷试办未受理：W1 归期复核 {review.get('复核号') if review else ''} "
                "尚未由归期员确认；请先确认 W1 迟报后再由立项办办理补卷。",
                entry=record,
            )

        # 受理成功：生成补卷包并回写观测/回执/迟报件的承接关系
        package = self._build_supplement_package(record)
        with evidence_store.edit("evidence_supplement") as supplements:
            target = next(s for s in supplements if s["id"] == record["id"])
            target["包文件名"] = package["包文件名"]
            target["包字节数"] = package["包字节数"]
            target["包sha256"] = package["包sha256"]
            record.update({k: target[k] for k in ("包文件名", "包字节数", "包sha256")})
        with evidence_store.edit("late_report") as late_reports:
            target_late = next(r for r in late_reports if r.get("迟报编号") == late_no)
            target_late["承接方"] = "补卷"
            target_late["承接补卷号"] = record["补卷号"]
        with evidence_store.edit("evidence_observation") as observations:
            for obs in observations:
                if obs.get("关联迟报编号") == late_no:
                    obs["入卷状态"] = "补卷入卷"
                    obs["所属卷号"] = record["补卷号"]
        with evidence_store.edit("adoption_receipt") as receipts:
            for receipt in receipts:
                if receipt.get("关联迟报编号") == late_no:
                    receipt["卷号"] = record["补卷号"]
        self._audit(
            "受理补卷·承接迟报", applicant, "补卷申请", record["补卷号"], "已受理",
            f"另一人 {applicant} 以同一 W1 迟报 {late_no} 试办补卷获受理，"
            f"补卷 {record['补卷号']} 成为迟报承接渠道并生成勘误证据包。",
        )
        return ok(
            f"补卷 {record['补卷号']} 已受理：由补卷负责承接 W1 迟报，"
            "迟到观测与回执分类为『供后续勘误』。",
            entry=record,
            content_url=None,
            package={"包文件名": package["包文件名"], "包字节数": package["包字节数"],
                     "包sha256": package["包sha256"]},
            adjudication=self.receipt_check(late_no),
        )

    def supplement_content_file(self, supplement_id: int) -> tuple[Path, str, dict[str, str]]:
        """返回补卷证据包 (路径, 下载文件名, 响应头)。"""
        supplement = next(
            (s for s in evidence_store.load("evidence_supplement") if s["id"] == supplement_id),
            None,
        )
        if supplement is None:
            raise FileNotFoundError(f"补卷申请 {supplement_id} 不存在")
        if supplement.get("status") != "已受理" or not supplement.get("包文件名"):
            raise PermissionError(f"补卷 {supplement.get('申请号')} 尚未受理或证据包未生成")
        path = PACKAGE_DIR / supplement["包文件名"]
        if not path.exists():
            raise FileNotFoundError(f"补卷包文件缺失：{supplement['包文件名']}")
        headers = {
            "X-Evidence-Supplement-No": supplement.get("补卷号", ""),
            "X-Evidence-Late-No": supplement.get("关联迟报编号", ""),
            "X-Package-Sha256": supplement.get("包sha256", ""),
        }
        return path, supplement["包文件名"], headers

    # ------------------------------------------------------------------
    # 地下水监测：回执核对与承接判定
    # ------------------------------------------------------------------

    def receipt_check(self, late_no: str = LATE_REPORT_NO) -> dict[str, Any]:
        late = self._find("late_report", "迟报编号", late_no)
        if late is None:
            return fail(f"迟报资料 {late_no} 不存在")
        review = next(
            (r for r in evidence_store.load("period_review")
             if r.get("复核号") == late.get("复核号") or r.get("迟报编号") == late_no),
            None,
        )
        volume = self._resolve_volume(FIRST_VOLUME_NO)
        downloads = [d for d in evidence_store.load("evidence_download")
                     if d.get("卷号") == FIRST_VOLUME_NO]
        first_download = downloads[-1] if downloads else None
        supplements = [s for s in evidence_store.load("evidence_supplement")
                       if s.get("关联迟报编号") == late_no]
        accepted = [s for s in supplements if s.get("status") == "已受理"]
        confirmed = bool(review and review.get("status") == "已确认")

        w1_obs = [o for o in evidence_store.load("evidence_observation") if o.get("批次") == "W1"]
        adopted_facts = [o for o in w1_obs if o.get("采用结论") == "原公报已采用"]
        late_obs = [o for o in w1_obs if o.get("关联迟报编号") == late_no]
        w2_obs = [o for o in evidence_store.load("evidence_observation") if o.get("批次") == "W2"]
        w1_receipts = [r for r in evidence_store.load("adoption_receipt")
                       if r.get("批次") == "W1"]

        retry_channel = {
            "渠道": "首卷重试",
            "卷号": FIRST_VOLUME_NO,
            "卷状态": volume.get("status") if volume else "",
            "请求号": first_download.get("请求号") if first_download else "",
            "原下载人": first_download.get("请求人") if first_download else COMPILER,
            "请求状态": first_download.get("status") if first_download else "",
            "重试次数": first_download.get("重试次数", 0) if first_download else 0,
            "完整包sha256": first_download.get("包sha256", "") if first_download else "",
            "承接迟报": False,
            "职责": "原下载人凭首卷号重新取得批准时冻结的首卷完整包"
                    "（年度公报依据 + W1三条已采用观测 + 采纳回执）",
            "判定理由": "首卷内容在批准时固化，只包含2025公报发布时实际采用的三条观测；"
                       "下载中断后的重试仅恢复同一首卷的完整文件，不吸收、不承接迟到资料。",
        }
        supplement_channel = {
            "渠道": "补卷",
            "补卷号": accepted[0].get("补卷号") if accepted else "",
            "申请号": accepted[0].get("申请号") if accepted else "",
            "申请人": accepted[0].get("申请人") if accepted else "",
            "申请单位": accepted[0].get("申请单位") if accepted else "立项办",
            "状态": accepted[0].get("status") if accepted else ("未受理" if confirmed else "待归期确认"),
            "承接迟报": bool(accepted),
            "职责": "立项办以同一 W1 迟报办理补卷，承接迟到资料，"
                    "其观测采纳回执改判『供后续勘误』，供2025公报后续勘误。",
            "判定理由": "归期确认锁定 W1 归属后，补卷是唯一以该迟报为对象的正式卷宗；"
                       "同一迟报不得重复立项，首卷重试不是迟报的承接渠道。",
            "历史试办记录": [
                {"申请号": s.get("申请号"), "申请人": s.get("申请人"),
                 "状态": s.get("status"), "退回原因": s.get("退回原因", "")}
                for s in supplements
            ],
        }

        if accepted:
            winner = f"补卷 {accepted[0].get('补卷号')}"
            verdict = (
                f"W1 迟报 {late_no} 由补卷 {accepted[0].get('补卷号')} "
                f"（立项办 {accepted[0].get('申请人')}）负责承接；"
                f"原下载人 {COMPILER} 凭首卷号 {FIRST_VOLUME_NO} 的重试只恢复首卷完整下载，不承接迟报。"
            )
        elif confirmed:
            winner = "待补卷受理（归期已确认）"
            verdict = "W1 迟报已确认，但尚无受理补卷；下一步应由立项办另一人以同一迟报试办补卷承接。"
        else:
            winner = "尚未锁定（归期复核待确认）"
            verdict = "W1 归期复核尚未确认，首卷重试与补卷试办均不能最终承接迟报；" \
                      "须先由归期员确认 W1 迟报。"

        return {
            "ok": True,
            "核对环节": "地下水监测·卷宗观测采纳回执核对",
            "迟报编号": late_no,
            "迟报件": late,
            "归期复核": review,
            "确认后分类": self._classification(),
            "原公报三条采用事实": [
                {
                    "观测编号": o.get("观测编号"),
                    "监测井号": o.get("监测井号"),
                    "观测要素": o.get("观测要素"),
                    "观测值": f"{o.get('观测值')}{o.get('单位', '')}",
                    "观测日期": o.get("观测日期"),
                    "采纳回执": o.get("回执编号"),
                    "所在卷号": o.get("所属卷号"),
                    "采纳结论": o.get("采用结论"),
                }
                for o in adopted_facts
            ],
            "W1迟到观测": [
                {"观测编号": o.get("观测编号"), "监测井号": o.get("监测井号"),
                 "回执编号": o.get("回执编号"), "采用结论": o.get("采用结论"),
                 "入卷状态": o.get("入卷状态"), "所属卷号": o.get("所属卷号")}
                for o in late_obs
            ],
            "W2状态": {
                "批次": "W2",
                "确认状态": "待确认",
                "观测": [o.get("观测编号") for o in w2_obs],
                "是否入卷": False,
                "说明": "W2 尚待确认，不能进入正式公报证据卷。",
            },
            "渠道核对": [retry_channel, supplement_channel],
            "承接判定": {"承接方": winner, "判定结论": verdict},
            "可核验性": {
                "原公报三条采用事实仍可核验": len(adopted_facts) == 3
                and all(o.get("回执编号") for o in adopted_facts),
                "首卷三张回执在册": len([r for r in w1_receipts if r.get("采纳结论") == "原公报已采用"]) == 3,
                "W2未入卷": all(o.get("入卷状态") == "未入卷" for o in w2_obs),
                "归期复核已确认": confirmed,
                "补卷已承接": bool(accepted),
            },
        }

    def groundwater_crosscheck(self) -> dict[str, Any]:
        """把卷宗观测与地下水监测模块的后续记录按监测井号核对。"""
        gw_rows = store.rows("groundwater_level")
        gw_by_well: dict[str, list[dict[str, Any]]] = {}
        for row in gw_rows:
            gw_by_well.setdefault(row.get("监测井号", ""), []).append(row)

        items = []
        for obs in evidence_store.load("evidence_observation"):
            well = obs.get("监测井号", "")
            later = [
                {k: g.get(k) for k in [
                    "id", "监测井号", "地下水埋深", "地下水水位", "水温",
                    "监测人", "监测日期", "status", "备注说明",
                ]}
                for g in gw_by_well.get(well, [])
            ]
            conclusion = obs.get("采用结论", "")
            if conclusion == "原公报已采用":
                classify = "已入卷·原公报已采用"
            elif conclusion == "迟报确认·供后续勘误":
                classify = "W1迟到·归期已确认·补卷承接供勘误"
            elif obs.get("批次") == "W1":
                classify = "W1迟到·归期复核待确认"
            else:
                classify = "W2待确认·未入卷"
            items.append({
                "观测编号": obs.get("观测编号"),
                "批次": obs.get("批次"),
                "监测井号": well,
                "卷宗观测": {
                    "观测要素": obs.get("观测要素"),
                    "观测值": f"{obs.get('观测值')}{obs.get('单位', '')}",
                    "观测日期": obs.get("观测日期"),
                    "采用结论": conclusion,
                    "入卷状态": obs.get("入卷状态"),
                    "所属卷号": obs.get("所属卷号"),
                    "回执编号": obs.get("回执编号"),
                },
                "地下水监测后续记录": later,
                "核对分类": classify,
            })
        return {
            "核对环节": "编制人下载后与地下水监测核对已入卷和迟到的观测",
            "地下水监测记录总数": len(gw_rows),
            "items": items,
            "summary": {
                "已入卷_原公报采用": sum(1 for i in items if i["核对分类"].startswith("已入卷")),
                "W1迟到": sum(1 for i in items if i["核对分类"].startswith("W1迟到")),
                "W2待确认未入卷": sum(1 for i in items if i["核对分类"].startswith("W2")),
                "关联到地下水监测档案的观测数": sum(
                    1 for i in items if i["地下水监测后续记录"]),
            },
        }

    # ------------------------------------------------------------------
    # 公报 ↔ 卷号 再次对应查验
    # ------------------------------------------------------------------

    def correspondence(self, year: str = BULLETIN_YEAR, scope: str = BULLETIN_SCOPE,
                        record_audit: bool = False, operator: str = COMPILER) -> dict[str, Any]:
        bulletins = [
            r for r in store.rows("water_resource")
            if str(r.get("公报年份")) == str(year)
            and (not scope or scope in str(r.get("公报范围", "")) or str(r.get("公报范围")) in scope)
        ]
        volumes = [
            v for v in evidence_store.load("evidence_volume")
            if str(v.get("公报年份")) == str(year)
            and (not scope or scope in str(v.get("公报范围", "")))
        ]
        volume_nos = {v.get("卷号") for v in volumes}
        downloads = [
            d for d in evidence_store.load("evidence_download")
            if d.get("卷号") in volume_nos
        ]
        supplements = [
            s for s in evidence_store.load("evidence_supplement")
            if s.get("关联首卷号") in volume_nos or s.get("批次") == "W1"
        ]
        consistent = bool(bulletins and volumes) and all(
            str(v.get("公报年份")) == str(year) and scope in str(v.get("公报范围", ""))
            for v in volumes
        )
        result = {
            "ok": True,
            "查验项": "已下载的年度公报与相应证据卷号码再次对应查验",
            "查询条件": {"公报年份": year, "公报范围": scope},
            "年度公报": [
                {k: b.get(k) for k in [
                    "id", "公报年份", "公报范围", "水资源量", "status", "编制人",
                    "编制日期", "备注说明",
                ]}
                for b in bulletins
            ],
            "证据卷": [
                {"卷号": v.get("卷号"), "卷别": v.get("卷别"), "状态": v.get("status"),
                 "审批人": v.get("审批人"), "批准时间": v.get("批准时间"),
                 "包文件名": v.get("包文件名"), "包sha256": v.get("包sha256")}
                for v in volumes
            ],
            "下载记录": [
                {"请求号": d.get("请求号"), "卷号": d.get("卷号"), "请求人": d.get("请求人"),
                 "状态": d.get("status"), "重试次数": d.get("重试次数"),
                 "完成时间": d.get("完成时间"), "包sha256": d.get("包sha256")}
                for d in downloads
            ],
            "补卷记录": [
                {"申请号": s.get("申请号"), "补卷号": s.get("补卷号"),
                 "申请人": s.get("申请人"), "状态": s.get("status"),
                 "关联迟报编号": s.get("关联迟报编号")}
                for s in supplements
            ],
            "对应一致": consistent,
            "查验结论": (
                f"{year}年{scope}年度公报档案与证据卷号 "
                f"{'、'.join(sorted(volume_nos)) or '（无）'} 对应一致；"
                "下载请求号码、重试与包 sha256 可再次核验。"
                if consistent else "未找到一一对应的公报与证据卷，请检查年份/范围。"
            ),
        }
        if record_audit:
            self._audit("再次对应查验", operator, "对应查验", f"{year}-{scope}",
                        "对应一致" if consistent else "不一致", result["查验结论"])
        return result

    # ------------------------------------------------------------------
    # 卷宗观测/回执导出
    # ------------------------------------------------------------------

    def volume_observations(self, volume_no: str) -> dict[str, Any]:
        volume = self._resolve_volume(volume_no)
        if volume is None:
            return fail(f"证据卷 {volume_no} 不存在")
        return ok("卷宗实际采用观测", 卷号=volume_no, items=self._observations_for_volume(volume))

    def volume_receipts(self, volume_no: str) -> dict[str, Any]:
        volume = self._resolve_volume(volume_no)
        if volume is None:
            return fail(f"证据卷 {volume_no} 不存在")
        return ok("卷宗观测采纳回执", 卷号=volume_no, items=self._receipts_for_volume(volume))

    def volume_csv(self, volume_no: str, kind: str) -> tuple[str, bytes, str]:
        volume = self._resolve_volume(volume_no)
        if volume is None:
            raise KeyError(volume_no)
        if kind == "receipts":
            return f"{volume_no}_receipts.csv", _csv_bytes(
                RECEIPT_COLUMNS, self._receipts_for_volume(volume)), "text/csv; charset=utf-8"
        return f"{volume_no}_observations.csv", _csv_bytes(
            OBSERVATION_COLUMNS, self._observations_for_volume(volume)), "text/csv; charset=utf-8"


evidence_case = EvidenceCaseService()
