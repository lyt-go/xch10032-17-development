"""跨期公报证据卷路由。

- ``/api/evidence/*``：证据卷、下载请求、归期复核、补卷、回执核对、对应查验。
- ``/api/groundwater/receipt-check`` 与 ``/api/groundwater/evidence-crosscheck``：
  任务书指定的「在地下水监测办理回执核对」入口，复用同一领域服务。

业务判断全部在 ``app.services.evidence_case``，本文件只做参数绑定与响应封装。
业务规则不满足时按本系统既有约定返回 HTTP 200 + ``{ok: false, message}``，
便于工作台与验收脚本统一处理。
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import FileResponse, Response

from app.services.evidence_case import evidence_case

router = APIRouter(tags=["跨期公报证据卷"])


def _csv_disposition(ascii_name: str, chinese_name: str) -> str:
    """同时给 ASCII 回退名与 RFC 5987 百分号编码中文名（HTTP 头只能 latin-1）。"""
    return (
        f'attachment; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(chinese_name)}"
    )


# ===== 目录与全量态势 =====

@router.get("/api/evidence")
def evidence_catalog() -> dict[str, Any]:
    """能力目录：关键号码、角色与全部端点，方便发现与对接。"""
    return evidence_case.catalog()


@router.get("/api/evidence/state")
def evidence_state() -> dict[str, Any]:
    """一次性返回证据卷场景的全部台账、汇总与不变量。"""
    return evidence_case.state()


@router.get("/api/evidence/audit")
def evidence_audit() -> dict[str, Any]:
    """卷宗动作审计轨迹（按发生顺序）。"""
    return {"items": evidence_case.list_audit(), "total": len(evidence_case.list_audit())}


# ===== 首卷：批准 / 观测 / 回执 / 导出 =====

@router.get("/api/evidence/volumes")
def list_volumes() -> dict[str, Any]:
    return {"items": evidence_case.state()["volumes"]}


@router.get("/api/evidence/volumes/{volume_no}")
def get_volume(volume_no: str) -> dict[str, Any]:
    result = evidence_case.volume_observations(volume_no)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["message"])
    state = evidence_case.state()
    volume = next((v for v in state["volumes"] if v.get("卷号") == volume_no), None)
    receipts = evidence_case.volume_receipts(volume_no)
    downloads = [d for d in state["downloads"] if d.get("卷号") == volume_no]
    return {
        "volume": volume,
        "observations": result["items"],
        "receipts": receipts["items"] if receipts["ok"] else [],
        "downloads": downloads,
    }


@router.post("/api/evidence/volumes/{volume_no}/approve")
def approve_volume(
    volume_no: str,
    payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    """批准首卷：生成含年度公报依据、三条采用观测与回执的完整证据包。"""
    result = evidence_case.approve_volume(
        volume_no,
        operator=payload.get("operator") or payload.get("操作人"),
        remark=payload.get("remark") or payload.get("备注"),
    )
    if not result["ok"]:
        raise HTTPException(status_code=404 if "不存在" in result["message"] else 409,
                            detail=result["message"])
    return result


@router.get("/api/evidence/volumes/{volume_no}/observations")
def volume_observations(volume_no: str) -> dict[str, Any]:
    result = evidence_case.volume_observations(volume_no)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@router.get("/api/evidence/volumes/{volume_no}/receipts")
def volume_receipts(volume_no: str) -> dict[str, Any]:
    result = evidence_case.volume_receipts(volume_no)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@router.get("/api/evidence/volumes/{volume_no}/export")
def export_volume(
    volume_no: str,
    kind: str = Query(default="observations", pattern="^(observations|receipts)$"),
) -> StreamingResponse:
    """导出卷宗实际采用的观测 CSV 或观测采纳回执 CSV。"""
    try:
        filename, content, media_type = evidence_case.volume_csv(volume_no, kind)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"证据卷 {volume_no} 不存在")
    chinese_name = (
        f"{volume_no}_观测采纳回执.csv" if kind == "receipts"
        else f"{volume_no}_实际采用观测.csv"
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": _csv_disposition(filename, chinese_name)},
    )


# ===== 下载请求：发起 / 模拟中断 / 重试 / 取包 =====

@router.post("/api/evidence/downloads")
def create_download(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    result = evidence_case.create_download(payload)
    if not result["ok"]:
        raise HTTPException(status_code=409, detail=result["message"])
    return result


@router.post("/api/evidence/downloads/{request_id}/interrupt")
def interrupt_download(
    request_id: int,
    payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    """模拟批准首卷后下载半途断开（记录断点与部分字节）。"""
    result = evidence_case.interrupt_download(
        request_id=request_id,
        ratio=float(payload.get("ratio", 0.5) or 0.5),
        operator=payload.get("operator") or payload.get("操作人"),
    )
    if not result["ok"]:
        raise HTTPException(status_code=409, detail=result["message"])
    return result


@router.post("/api/evidence/downloads/interrupt-by-volume")
def interrupt_by_volume(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """按首卷号定位最近下载请求并模拟中断（验收脚本便于使用）。"""
    result = evidence_case.interrupt_download(
        request_no=payload.get("请求号") or payload.get("request_no"),
        volume_no=payload.get("卷号") or payload.get("volume_no"),
        ratio=float(payload.get("ratio", 0.5) or 0.5),
        operator=payload.get("operator") or payload.get("操作人"),
    )
    if not result["ok"]:
        raise HTTPException(status_code=409, detail=result["message"])
    return result


@router.post("/api/evidence/downloads/{request_id}/retry")
def retry_download(
    request_id: int,
    payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    """原下载人重试指定下载请求（可带操作人做身份校验）。"""
    result = evidence_case.retry_download(
        request_id=request_id,
        requester=payload.get("请求人") or payload.get("requester"),
        operator=payload.get("operator") or payload.get("操作人"),
    )
    if not result["ok"]:
        raise HTTPException(status_code=409, detail=result["message"])
    return result


@router.post("/api/evidence/downloads/retry-by-volume")
def retry_by_volume(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """原下载人凭首卷号重试：定位该卷最近一次下载请求并完成完整下载。"""
    result = evidence_case.retry_download(
        request_no=payload.get("请求号") or payload.get("request_no"),
        volume_no=payload.get("卷号") or payload.get("volume_no"),
        requester=payload.get("请求人") or payload.get("requester"),
        operator=payload.get("operator") or payload.get("操作人"),
    )
    if not result["ok"]:
        # 身份不符等业务拒绝保留 200 + ok:false 更适合脚本断言；
        # 这里统一返回 200 响应体（FastAPI 直接返回 dict 即可）。
        return result
    return result


@router.get("/api/evidence/downloads/{request_id}/content")
def download_content(
    request_id: int,
    partial: bool = Query(default=False, description="取中断时的断点部分文件"),
):
    """下载证据包 zip；仅已完成请求可取完整包，partial=true 取断点文件。"""
    try:
        path, filename, media_type, extra_headers = evidence_case.content_file(
            request_id, partial=partial)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return FileResponse(
        str(path), filename=filename, media_type=media_type, headers=extra_headers
    )


# ===== 归期复核 =====

@router.get("/api/evidence/reviews")
def list_reviews() -> dict[str, Any]:
    state = evidence_case.state()
    return {"items": state["reviews"], "pending_count": state["summary"]["可办理归期复核数"]}


@router.post("/api/evidence/reviews/{review_ref}/confirm")
def confirm_review(
    review_ref: str,
    payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    """归期员确认 W1 迟报：回执区分『原公报已采用』与『供后续勘误』。"""
    result = evidence_case.confirm_review(
        review_ref,
        operator=payload.get("operator") or payload.get("操作人"),
        conclusion=payload.get("conclusion") or payload.get("复核结论"),
    )
    if not result["ok"]:
        raise HTTPException(status_code=404 if "不存在" in result["message"] else 409,
                            detail=result["message"])
    return result


# ===== 补卷立项 =====

@router.get("/api/evidence/supplements")
def list_supplements() -> dict[str, Any]:
    return {"items": evidence_case.state()["supplements"]}


@router.get("/api/evidence/supplements/{supplement_id}/content")
def download_supplement_content(supplement_id: int):
    """下载已受理补卷的勘误证据包 zip。"""
    try:
        path, filename, extra_headers = evidence_case.supplement_content_file(supplement_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return FileResponse(str(path), filename=filename, media_type="application/zip",
                        headers=extra_headers)


@router.post("/api/evidence/supplements")
def apply_supplement(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """立项办以同一迟报试办补卷；复核未确认退回，确认后受理并唯一承接迟报。"""
    return evidence_case.apply_supplement(payload)


# ===== 地下水监测侧：回执核对 / 跨模块核对 =====

@router.get("/api/groundwater/receipt-check")
def groundwater_receipt_check(
    迟报编号: str = Query(default="LATE-W1-001"),
) -> dict[str, Any]:
    """在地下水监测办理卷宗观测采纳回执核对，判定首卷重试与补卷谁承接迟报。"""
    result = evidence_case.receipt_check(迟报编号)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@router.get("/api/groundwater/evidence-crosscheck")
def groundwater_evidence_crosscheck() -> dict[str, Any]:
    """卷宗观测与地下水监测后续记录按监测井号核对（已入卷 / 迟到 / W2）。"""
    return evidence_case.groundwater_crosscheck()


# ===== 公报 ↔ 卷号 再次对应查验 =====

@router.get("/api/evidence/correspondence")
def correspondence(
    公报年份: str = Query(default="2025"),
    公报范围: str = Query(default="长江流域"),
) -> dict[str, Any]:
    return evidence_case.correspondence(公报年份, 公报范围)


@router.post("/api/evidence/correspondence/verify")
def correspondence_verify(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """显式再次对应查验并写入审计轨迹。"""
    return evidence_case.correspondence(
        year=str(payload.get("公报年份") or "2025"),
        scope=str(payload.get("公报范围") or "长江流域"),
        record_audit=True,
        operator=str(payload.get("operator") or "张长江"),
    )
