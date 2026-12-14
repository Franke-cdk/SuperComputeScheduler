"""Convert a verified local submission to an editable, transient Windows form."""
import json

from .common import MIB, Problem, manifest


def check_adapter(values, catalog):
    item = next((row for row in catalog if row["id"] == values["software"] and row["enabled"]), None)
    mode = values["mode"]
    if (not item or item["version"] != values["version"]
            or (mode == "interactive" and not item.get("interactive"))
            or (mode == "batch" and item.get("interactive_only"))):
        raise Problem("draft_adapter_changed", 409)


def form_values(draft, saved, catalog):
    check_adapter(draft, catalog)
    values = {k: str(draft[k]) for k in ("client", "project", "name", "software", "version", "mode",
                                         "estimated_seconds", "input_dir")}
    values.update({k: str(v) for k, v in draft["resources"].items()})
    values.update(project_dir=saved.get("project", ""), result_dir=saved.get("result", ""),
                  local_quota_mb=str(saved.get("quota", 4096)), toolboxes=", ".join(draft["toolboxes"]),
                  params=json.dumps(draft["params"], ensure_ascii=False, allow_nan=False))
    return values


def review(source, spec, target, original, *, auto=False):
    """Read the current source on a worker thread. Never open the old result files."""
    current = manifest(source)
    size = sum(item["size"] for item in current)
    if size > spec["resources"]["scratch_mb"] * MIB // 2:
        raise Problem("inputs_exceed_half_scratch_budget", 409)
    before = {f["path"]: f["sha256"] for f in original}
    after = {f["path"]: f["sha256"] for f in current}
    added = after.keys() - before.keys()
    removed = before.keys() - after.keys()
    changed = {key for key in before.keys() & after.keys() if before[key] != after[key]}
    changes = f"相比原提交，新增 {len(added)} 个，修改 {len(changed)} 个，移除 {len(removed)} 个。"
    names = sorted(added | changed | removed)
    if names:
        changes += "\n" + "\n".join(name[:72] for name in names[:3])
        if len(names) > 3:
            changes += f"\n另有 {len(names) - 3} 个变化。"
    r = spec["resources"]
    text = (f"{spec['name']}\n{spec['software']} {spec['version']}   ·   {spec['mode']}\n"
            f"CPU {r['cpu']}    内存 {r['ram_mb']} MB    暂存 {r['scratch_mb']} MB    估时 {spec['estimated_seconds']} 秒\n"
            f"结果取回方式    {'自动' if auto else '手动'}\n"
            f"输入目录  {source}\n结果目录  {target['result']}\n\n"
            f"本次将上传当前目录全部 {len(current)} 个文件，共 {size:,} B。\n{changes}\n\n"
            "将使用新任务编号，重新申请资源和许可。确认提交？")
    return current, text
