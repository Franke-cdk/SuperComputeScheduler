"""Presentation and private job destinations for the Windows client."""
from __future__ import annotations

import hashlib
import json
import math
import time
import uuid
from pathlib import Path

from .common import ROOT, Problem, atomic_json, child, read_json
from .receipts import checked_bytes

STATES = {"queued": "排队中", "uploading": "上传中", "running": "运行中", "returning": "待取回",
          "completed": "已完成", "failed": "失败", "expired": "暂存已清理", "canceled": "已取消", "interrupted": "已中断"}
REASONS = {
    "pool_grants_required": "请在「算力互助」申请算力和任务暂存，获准后选择目标设备",
    "pool_device_mismatch": "请先登记本机。每份互助凭据只绑定一台设备",
    "pool_member_required": "请使用独立的普通成员连接文件",
    "pool_peer_unavailable": "请核对对方的配对码，不能向自己申请",
    "pool_decision_denied": "只有被申请的设备能审批。请刷新后核对最新状态",
    "pool_request_exists": "该权限已经申请或获准",
    "pool_waiting": "等待获准的设备上线或释放资源",
    "pool_not_offering": "目标设备当前未接单，请对方检查贡献开关和连接",
    "pool_ram_limit": "内存申请超过对方贡献上限，请调整申请或联系对方提高额度",
    "pool_scratch_limit": "暂存申请超过对方贡献上限，请调整申请或联系对方提高额度",
    "pool_busy": "目标设备有其他任务占用额度，等待释放",
    "pool_awaiting_pull": "当前额度充足，等待目标设备领取",
    "pool_invalid_ram_mb": "互助任务的内存申请须为 128 至 4096 MB",
    "pool_invalid_scratch_mb": "互助任务的暂存申请须为 4 至 1024 MB",
    "pool_grant_expired": "设备授权已过期或被撤销",
    "pool_lease_expired": "设备未在规定时间内交付，任务已中断",
    "pool_worker_failed": "共享设备未能完成内置计算",
    "pool_single_cpu": "内置共享算例每项只需 1 份 CPU",
    "pool_solver_only": "互助服务只接受内置模型的批处理",
    "pool_capacity_unavailable": "可用资源不足，请调低额度或等待本机释放资源",
    "invalid_pool_request": "请核对配对码和额度",
    "invalid_pool_model": "只接受单个 model.json，包含长度、源强和 3 至 2001 个网格点",
    "server_directory_in_use": "专属服务目录已有其他内容，请保留原目录并换用空的私有目录",
    "custom_interpreter_configured": "管理员已配置其他解释器，请在原配置中维护",
    "invalid_installation": "版本文件校验失败，已停止切换，请重新解压可信源码包",
    "install_folder_busy": "安装位置已存在其他文件，未覆盖",
    "no_previous_release": "尚无可切换的上个版本",
    "preflight_server_unsupported": "服务端尚不支持提交前检查，请联系管理员更新",
    "input_file_count_exceeded": "输入文件过多，请只选择本次任务需要的文件夹",
    "invalid_manifest": "请核对文件清单和文件数上限",
    "invalid_file_size": "输入文件大小无效，请检查文件和可用暂存空间",
    "invalid_link_folder": "请选择源码目录以外的本地项目文件夹",
    "invalid_link_config": "链接配置格式有误，请检查入口、文件列表和回传规则",
    "link_file_exists": "已存在项目配置，请直接选择链接文件夹，原文件未覆盖",
    "link_not_initialized": "尚未创建链接配置，请先选择项目入口",
    "private_project_file": "不能上传凭据、隐藏文件、私有配置或已回传目录",
    "linked_file_missing_or_duplicate": "文件清单中有重复或缺失的文件，请核对后再提交",
    "invalid_link_repair": "请处理全部缺失项。只能移除不再需要的依赖，入口必须保留",
    "link_restore_adapter": "请从自己的备份恢复 scs_adapter.py，再点「重新检查」。系统不会替换自定义脚本",
    "link_repair_stale": "配置或缺失文件清单已变化，请重新检查后再修复",
    "link_repair_backend": "新入口须与原入口使用同一种求解器或解释器",
    "link_adapter_mismatch": "服务端没有匹配的批处理适配器，请核对软件标识",
    "unsupported_project_entry": "请选择 Python、MATLAB、原生仿真工程或内置示例入口",
    "linked_project_changed": "确认后项目又有变化，尚未提交。请重新核对文件",
    "use_linked_folder": "请从「链接文件夹」核对清单后再次提交",
    "native_model_missing": "没有生成非空的原生工程，任务未通过交付检查。请查看错误日志",
    "invalid_model_project": "请检查模型副本位置与本地配额",
    "invalid_local_demo": "模型长度应为正数且不超过 1000000，源项应为有限数，网格点数为 3 至 10001 的整数",
    "invalid_local_model": "请选择常规非空模型文件，不能使用链接或重定向目录",
    "local_model_changed": "复制时模型发生了变化，请保存并关闭后重试",
    "local_model_quota": "模型工作副本超过本地配额，请清理旧副本或提高限额",
    "local_association_unavailable": "无法打开本机软件，请检查软件安装、版本和 Windows 文件关联",
    "native_model_unavailable": "此任务没有可以本机复查的原生工程",
    "unsupported_local_model": "仅支持 fsp、lms、mph 和内置 model.json 的本机检查",
    "linked_entry_outside": "入口和依赖文件必须在链接文件夹内",
    "use_builtin_editor": "请在客户端使用本机模型编辑器打开内置示例",
    "invalid_local_quota_mb": "本地限额请填写正整数 MB",
    "invalid_relative_path": "请缩短输入相对路径并检查 Windows 保留名和特殊字符",
    "links_forbidden": "请从输入目录移除符号链接和目录联接",
    "duplicate_or_overlapping_path": "输入路径重复或重叠，请检查大小写不同的同名文件",
    "request_too_large": "文件清单和任务信息超过 128 KiB，请精简文件数量、名称或参数",
    "invalid_client": "客户需为 1 至 100 个字符且无控制字符",
    "invalid_project": "项目需为 1 至 100 个字符且无控制字符",
    "invalid_name": "任务名称需为 1 至 100 个字符且无控制字符",
    "toolbox_not_declared": "工具箱未登记，请核对名称和软件版本",
    "toolbox_license_mapping_required": "请联系管理员配置工具箱许可对应关系",
    "adapter_requires_interactive_mode": "该软件仅支持交互模式，请选择 interactive",
    "adapter_executable_unavailable": "服务端程序不可用，请联系管理员核对运行环境",
    "gui_executable_unavailable": "服务端图形程序不可用，请联系管理员核对交互环境",
    "exact_version_required": "版本与服务端不一致，请重新选择软件",
    "scratch_disk_full": "服务端暂存盘剩余空间不足，请联系管理员",
    "draft_local_record_required": "没有匹配的本机提交记录。请使用原连接、凭据和设备，或从「新建任务」填表",
    "draft_special_job": "请对上传中的任务使用断线恢复，对版本或续训任务使用继续编辑或继续训练",
    "draft_record_mismatch": "本机提交记录与服务端不一致。请使用「新建任务」重新填写",
    "draft_inputs_changed": "输入文件在核对后又有变化，尚未新建任务。请重新检查并提交",
    "draft_adapter_changed": "原软件版本、模式或工具箱已不可用。请新建任务并核对软件选择",
    "draft_server_unsupported": "服务端还不支持复用设置，请先更新服务端",
    "local_result_target_exists": "已有同名任务目录或断点。请先核对文件，必要时在任务中心另存到新目录",
    "result_recovery_pending": "已有下载提醒，请在「断线恢复」中按原目录继续",
    "result_already_indexed": "本机已登记结果，先到「本地结果库」核验并检查断线提醒",
    "result_no_longer_waiting": "任务已取回、已清理或不再符合条件，请刷新确认",
    "local_result_not_indexed": "本设备还未登记该结果，请先用原连接文件取回",
    "local_result_index_damaged": "本地结果记录损坏，请在服务端清理前重新取回",
    "unsafe_local_result_path": "结果目录已指向其他位置，已停止读取，请检查目录和链接",
    "local_lab_results_unavailable": "未找到本机实验室的普通客户端记录。请先启动本机实验室，并取回一次结果",
    "offline_connection_unavailable": "找不到原用户连接文件或本机设备记录，请检查私有客户端目录",
    "result_file_missing": "本机文件缺失，请恢复原文件或在服务器清理前重新取回",
    "preview_too_large": "示例预览文件过大，请使用结果目录查看",
    "invalid_result_preview": "示例曲线格式无法读取，请打开结果目录检查文件",
    "invalid_additional_epochs": "新增轮数必须是正整数，累计轮数不能超过 100000",
    "training_checkpoint_unavailable": "没有可复用的示例检查点，请确认原任务、账户和服务端版本",
    "training_source_mismatch": "续训文件或软件能力与原任务不一致，请核对原始任务",
    "local_checkpoint_changed": "检查点缺失或被修改。请恢复原文件，或在清理前点「另存结果…」取回副本",
    "local_dataset_changed": "找不到一致的原数据。请在「继续训练…」中点「重新定位…」选择原 dataset.json 所在目录",
    "local_idempotency_conflict": "请求编号已用于不同任务或保存目录，请恢复原请求，或为新操作使用新编号",
    "revision_not_found": "未找到自己的已保存版本，请先保存并同步模型",
    "revision_not_synced_to_client": "模型尚未同步完成，请在原设备完成保存",
    "revision_source_mismatch": "版本来源或文件清单不一致，请在保存该版本的设备和服务中重试",
    "local_revision_unavailable": "本机缺少该版本或保存记录，请在保存版本的设备上重试",
    "local_revision_changed": "本地版本的文件已改变，未上传。请恢复原副本，或用新建任务提交修改后的模型",
    "revision_reopen_unavailable": "当前服务端尚不支持从本地版本继续编辑，请先更新服务端",
    "local_lab_validation_failed": "示例校验失败，请检查测试输入和配置",
    "local_lab_wait_reason_not_observed": "没有观察到许可排队，请核对示例许可预算和并发设置",
    "local_lab_job_failed": "示例计算未成功，请查看全局队列中的失败原因",
    "local_lab_policy_incompatible": "测试需要至少 2 份 CPU、512 MB 内存和恰好 1 个 demo 许可名额。请核对预算后再运行",
    "local_lab_queue_timeout": "示例等待超时，请检查调度间隔及可用资源",
    "local_lab_check_space": "测试至少需要用户剩余 40 MB、管理员剩余 8 MB 和服务端剩余 48 MB 暂存",
    "new_session_capacity_below_reservations": "交互会话数不能低于已打开的会话数",
    "scheduler_pending": "等待调度器分配资源",
    "awaiting_verified_inputs": "输入尚未传完，可在原设备继续上传",
    "user_concurrency_limit": "已达到用户并发上限，当前任务或编辑会话结束后继续",
    "interactive_session_limit": "交互会话已满，等待空位",
    "interactive_lease_released_for_queued_solve": "编辑已结束，请查看新求解任务",
    "controller_shutdown": "本机服务已关闭，请检查输出后重新提交",
    "controller_restart_no_automatic_rerun": "服务重启，任务未自动重跑",
    "solver_exit_nonzero": "求解失败，请取回日志检查输入和运行环境",
    "runtime_or_scratch_limit": "运行时长或暂存空间超限",
    "scratch_limit_exceeded_outputs_removed": "暂存超限，服务端输出已移除",
    "retention_expired": "服务端已清理，可查看此前取回的本地副本",
    "user_canceled": "任务已取消",
    "process_launch_failed": "进程启动失败，请检查解释器与资源限制",
    "user_scratch_quota": "用户暂存不足。已完成任务在清理前也占预算，请减小暂存申请或联系管理员",
    "server_scratch_quota": "服务端暂存不足，请等待清理或减小申请",
    "inputs_exceed_half_scratch_budget": "输入文件超过暂存预算的一半，请增加暂存申请",
    "local_result_quota": "本地结果配额不足，请增加限额或更换目录",
    "local_disk_full": "本地磁盘空间不足，请更换结果目录",
    "private_state_must_be_outside_checkout": "请将本地项目与结果放在源码目录外",
    "adapter_disabled": "该软件尚未启用，请选择已启用的版本",
    "interactive_desktop_unavailable": "交互需要已登录且可用的 Windows 桌面",
    "interactive_broker_not_configured": "该软件未配置交互会话，请选择批处理",
    "batch_has_no_attached_interactive_session": "批处理任务没有可连接的窗口",
    "pending_or_failed_input_verify_window_before_saving": "输入还未确认，请检查实际画面再保存",
    "interactive_session_not_running": "编辑会话已结束，请返回任务中心",
    "connection_unavailable": "连接中断，重连后可在「断线恢复」中核对未确认的操作",
    "recovery_not_found": "未找到有效的本机提醒，请刷新列表或确认操作是否已完成",
    "recovery_in_progress": "此请求仍在处理，请勿重复恢复",
    "resume_account_mismatch": "恢复记录属于另一份连接凭据或设备，请使用原设备和连接文件",
    "resume_endpoint_mismatch": "服务地址与原请求不符，请使用原连接文件",
    "outputs_unavailable": "结果尚未生成或暂存已经清理，请核对原任务状态",
    "revision_expired": "该版本的服务器暂存已清理，请使用已有的本机副本",
    "unauthorized": "连接凭据无效，请重新选择连接文件",
    "admin_required": "需要管理员连接文件",
    "policy_changed_reload": "服务器规则已有改动，请点「重新读取规则」后核对本机草稿，再次预览",
    "policy_preview_stale": "规则或将受影响的任务已改变。请重新读取规则并再次预览",
    "invalid_policy_preview": "缺少有效的变更预览，请重新预览",
    "invalid_tick_seconds": "调度间隔需为 0.1 至 10 秒",
    "invalid_priority": "优先级需为 0 至 100 的整数",
    "invalid_max_running": "用户并发数至少为 1",
    "invalid_weight": "公平份额权重至少为 1",
    "invalid_max_files": "文件数上限至少为 1",
    "invalid_max_interactive_sessions": "交互会话数至少为 1",
    "invalid_retention_seconds": "完成后保留时间至少为 1 秒",
    "invalid_upload_ttl_seconds": "上传过期时间至少为 1 秒",
    "invalid_max_job_seconds": "任务时限至少为 1 秒",
    "invalid_license": "许可预算请填写非负整数",
    "invalid_cpu": "CPU 容量请填写非负整数，任务申请至少为 1",
    "invalid_ram_mb": "内存容量请填写非负整数，任务申请至少为 64 MB",
    "invalid_scratch_mb": "暂存请填写整数，用户或任务至少为 1 MB，服务器容量不能为负",
    "new_capacity_below_reservations": "新容量低于已预留的资源或许可，请先检查当前占用",
    "new_capacity_would_strand_job": "新预算会使已有任务无法运行",
    "new_user_quota_below_reservations": "用户暂存不能低于当前已预留的总量",
    "finish_local_lab_tasks_before_checks": "请等待本机上传、排队、求解或编辑结束，再启动验收",
    "local_lab_checks_already_running": "验收正在进行，请稍候",
    "local_inputs_changed_use_new_job_id": "本地输入已改变，请新建任务",
    "local_lab_port_unavailable": "实验室端口被占用，请稍后重试",
    "controller_already_running": "此实验室已在运行，请切换到已打开的管理员或客户端窗口",
    "model_save_failed": "模型未保存，请检查参数是否有效",
    "interactive_control_owned_by_another_device": "另一台设备正在控制，请先接管",
    "result_whole_sha256_mismatch_retry_results": "校验未通过，请重新取回",
    "input_output_overlap": "请让输入、结果和模型目录相互独立，避免重复上传",
    "invalid_form": "请填写客户、项目、任务名，资源和时长需为有效整数",
    "invalid_params": "参数应为 JSON 对象，例如 {}，序列化长度不超过 32000 个字符",
    "invalid_folders": "请选择已有的本地项目和输入目录，并设置结果目录",
    "directory_unavailable": "本地目录不可用，请检查磁盘和目录权限",
    "invalid_connection": "连接文件不可用，请选择管理员提供的用户连接文件",
    "gpu_device_assignment_not_implemented": "此版本暂不分配 GPU，请将 GPU 和显存设为 0",
}


def explain(code):
    if not code:
        return ""
    if code.startswith("waiting_license_"):
        return "等待许可名额 · " + code.removeprefix("waiting_license_")
    if code.startswith("license_capacity_unavailable_"):
        return "许可预算不足 · " + code.removeprefix("license_capacity_unavailable_")
    if code.startswith("request_exceeds_capacity_"):
        key = code.removeprefix("request_exceeds_capacity_")
        field = {"cpu": "CPU", "ram_mb": "内存", "scratch_mb": "暂存", "gpu": "GPU", "vram_mb": "显存"}
        return field.get(key, key) + "申请超过服务器容量，请在「资源与参数」调小申请"
    if code.startswith("waiting_"):
        return "等待资源 · " + code[8:]
    return REASONS.get(code, code)


def error_text(error):
    code = getattr(error, "code", None)
    if not code:
        code = "directory_unavailable" if isinstance(error, OSError) else type(error).__name__
    hint = explain(code)
    return hint if code == hint else f"{hint}  [{code}]"


def clock(stamp):
    return time.strftime("%H:%M:%S" if time.localtime(stamp)[:3] == time.localtime()[:3] else "%m-%d %H:%M",
                         time.localtime(stamp)) if stamp else "—"


def display_order(job):
    """Filtering the view must not change the global queue rank."""
    if job["state"] == "queued" and job.get("eta", {}).get("queue_position"):
        return 1, job["eta"]["queue_position"]
    return {"running": 0, "queued": 2, "uploading": 3, "returning": 4}.get(job["state"], 5), -job["created"]


def state_text(job):
    eta = job.get("eta", {})
    if job["state"] == "queued" and eta.get("queue_position"):
        return f"排队 {eta['queue_position']}/{eta['queue_size']}"
    return STATES[job["state"]]


def queue_hint(job):
    eta = job.get("eta", {})
    if "constraint" not in eta:
        return explain(job.get("reason"))
    reason = eta["constraint"]
    short = {"waiting_cpu": "等待 CPU", "waiting_ram_mb": "等待内存",
             "user_concurrency_limit": "等待账户并发名额", "interactive_session_limit": "等待交互会话"}
    why = short.get(reason) or explain(reason)
    delay = eta.get("wait_seconds")
    if delay is None:
        return (why + " · " if why else "") + "时间待定"
    if delay == 0:
        return "预算可用 · 等待调度"
    if delay < 60:
        remaining = f"{delay} 秒"
    elif delay < 3600:
        remaining = f"{math.ceil(delay / 60)} 分钟"
    else:
        remaining = f"{delay / 3600:.1f} 小时"
    return f"约等 {remaining} · {why}"


def peer_offer_text(kind, offered, available):
    """Use a plain limit label for coordinators that do not supply free quantities."""
    if not offered:
        return "当前未接单"
    def value(key):
        if available is None or key not in available:
            return str(offered[key])
        return f"{available[key]}/{offered[key]}"
    prefix = "上限 " if available is None else ""
    if kind == "compute":
        return prefix + f"CPU {value('cpu')} · 内存 {value('ram_mb')} MB"
    return prefix + f"暂存 {value('scratch_mb')} MB"


def estimate(job):
    eta = job["eta"]
    if job["state"] in {"running", "queued"}:
        updated = clock(eta["updated"])
        if job["state"] == "queued" and eta.get("estimated_start") is None:
            reason = {"unknown_overdue": "有任务超过申报时长，待资源释放后重估",
                      "unknown_horizon": "超出本次估算范围，等待后续更新"}.get(
                          eta.get("confidence"), "当前预算无法估出开始时间，请核对资源和许可")
            if eta.get("source") == "peer availability":
                reason = explain(eta.get("constraint"))
            return f"开始和完成时间待定 · {reason} · 申报 {eta['runtime_seconds']} 秒 · {updated} 更新"
        interval = eta.get("completion_range")
        end = "预计完成 " + " 至 ".join(clock(t) for t in interval) if interval else "已超估时，完成时间待定"
        if eta.get("start_range"):
            start = "预计开始 " + " 至 ".join(clock(t) for t in eta["start_range"])
        else:
            label = "开始于" if job["state"] == "running" else "预计开始"
            start = f"{label} {clock(eta['estimated_start'])}"
        basis = "资源与申报时长粗估" if "start_range" in eta else "串行粗估"
        return f"{start}   申报 {eta['runtime_seconds']} 秒   {end}   {basis} · {updated} 更新"
    if job.get("expires_at"):
        return f"结束于 {clock(job.get('finished'))}   服务端预计 {clock(job['expires_at'])} 清理   本地副本保留"
    return f"提交于 {clock(job['created'])}"


def submission(values):
    if any(not values[k].strip() for k in ("project_dir", "input_dir", "result_dir")):
        raise Problem("invalid_folders")
    project, source, result = (Path(values[k]).expanduser().resolve() for k in ("project_dir", "input_dir", "result_dir"))
    if not source.is_dir() or not project.is_dir() or (result.exists() and not result.is_dir()):
        raise Problem("invalid_folders")
    if project == ROOT or ROOT in project.parents or result == ROOT or ROOT in result.parents:
        raise Problem("private_state_must_be_outside_checkout")
    if (source == result or source in result.parents or result in source.parents or
            source in (project / "models").parents or source == project / "models"):
        raise Problem("input_output_overlap")
    try:
        params = json.loads(values["params"].strip() or "{}")
        if not isinstance(params, dict):
            raise ValueError()
        json.dumps(params, allow_nan=False)
    except ValueError:
        raise Problem("invalid_params") from None
    spec = {k: values[k].strip() for k in ("client", "project", "name", "software", "version", "mode")}
    try:
        resources = {k: int(values[k]) for k in ("cpu", "ram_mb", "scratch_mb", "gpu", "vram_mb")}
        quota, seconds = int(values["local_quota_mb"]), int(values["estimated_seconds"])
        if (not all(spec.values()) or min(quota, seconds, resources["cpu"], resources["scratch_mb"]) < 1
                or resources["ram_mb"] < 64 or seconds > 604800):
            raise ValueError()
    except ValueError:
        raise Problem("invalid_form") from None
    if resources["gpu"] or resources["vram_mb"]:
        raise Problem("gpu_device_assignment_not_implemented")
    spec.update(params=params, resources=resources, estimated_seconds=seconds,
                toolboxes=[t.strip() for t in values["toolboxes"].split(",") if t.strip()])
    return source, spec, {"project": str(project), "result": str(result), "quota": quota}


class Destinations:
    """Only this account's explicitly submitted jobs may trigger an automatic download."""
    def __init__(self, client):
        scope = hashlib.sha256((client.url + "\0" + client.token).encode()).hexdigest()
        self.file = client.state / "desktop-jobs" / (scope + ".json")
        self.items = read_json(self.file) if self.file.exists() else {}

    def set(self, identifier, **values):
        key = str(uuid.UUID(identifier))
        updated = {**self.items, key: {**self.items.get(key, {}), **values}}
        atomic_json(self.file, updated)
        self.items = updated

    def inherit(self, identifier, editor):
        if editor in self.items and identifier not in self.items and "project" in self.items[editor]:
            parent = self.items[editor]
            self.set(identifier, **{k: parent[k] for k in ("project", "result", "quota", "auto")})

    def discard_attempt(self, identifier):
        """Drop a fresh destination only when the reviewed upload never reached staging."""
        updated = {k: v for k, v in self.items.items() if k != identifier}
        atomic_json(self.file, updated)
        self.items = updated

    def folder(self, identifier):
        saved = self.items.get(identifier, {})
        if saved.get("delivered"):
            return child(Path(saved["result"]), str(uuid.UUID(identifier)))
        return None


def summary(folder, software, outputs):
    """Short numeric summaries for the supplied examples. Never execute downloaded code."""
    def number(value):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError()
        return f"{value:.6g}"

    if software not in {"neural-demo", "model-solve", "python-demo", "mock"}:
        return ""
    try:
        name = "predictions.json" if software == "neural-demo" else "result.json"
        if any(f["path"] == name and f["size"] > 65536 for f in outputs):
            return ""
        raw = checked_bytes(folder, outputs, name, 65536)
        if raw is None:
            return ""
        data = json.loads(raw)
        if software == "neural-demo":
            return f"准确率 {number(100 * data['accuracy'])}%    损失 {number(data['loss'])}"
        if software == "model-solve":
            return f"长度 {number(data['model']['length'])}    中心网格值 {number(data['center_grid_value'])}    最大值 {number(data['max_u'])}"
        if software in {"python-demo", "mock"}:
            return f"合计 {number(data['sum'])}    平方和 {number(data['sum_squares'])}"
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        pass
    return ""
