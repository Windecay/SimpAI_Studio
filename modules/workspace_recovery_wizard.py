"""Server console wizard for the offline workspace recovery command."""

import json
import os
from pathlib import Path

from modules import workspace_migration as migration


def _candidate_roots(studio):
    studio = Path(studio)
    configured = os.getenv("simpleai_userhome")
    default = studio / "users"
    candidates = [configured, default, studio.parent / "users", studio.parent.parent / "users"]
    for hint in (configured, default):
        if not hint:
            continue
        config = studio / hint / "config.txt"
        try:
            if config.is_file() and config.stat().st_size <= 2**20:
                settings = json.loads(config.read_text(encoding="utf-8-sig"))
                if isinstance(settings, dict) and isinstance(settings.get("path_userhome"), str):
                    candidates.insert(0, settings["path_userhome"])
        except (OSError, ValueError):
            continue
    found = []
    for guess in candidates:
        if not guess:
            continue
        path = Path(os.path.abspath(studio / guess))
        if path not in found and _real_dir(path) and migration._workspaces(path):
            found.append(path)
    return found


def _real_dir(path):
    return migration._kind(path) == "dir" and path.resolve() == path


def _choose_root(studio, read, write):
    candidates = _candidate_roots(studio)
    write("请选择服务端正在使用的用户目录（旧目录和新目录都应在里面）：")
    for index, root in enumerate(candidates, 1):
        write(f"  {index}. {root}")
    write("  P. 输入其他目录   Q. 退出")
    selected = read("选择：").strip()
    if selected.lower() == "p" or (not selected and not candidates):
        value = read("用户目录完整路径：").strip().strip('"')
        if value:
            path = Path(os.path.abspath(value))
            if not _real_dir(path):
                raise ValueError("用户目录不存在，或经过目录链接。请输入实际路径。")
            return path
    if selected.isascii() and selected.isdecimal() and 1 <= int(selected) <= len(candidates):
        return candidates[int(selected) - 1]
    if not selected and len(candidates) == 1:
        return candidates[0]
    return None


def _device_choices(plan):
    choices = {
        row["device"]: row["known_user_matches"] + row["admin_match"]
        for row in plan["candidates"] if row["known_user_matches"] or row["admin_match"]
    }
    for row in plan["suggested_devices"]:
        choices[row["device"]] = max(choices.get(row["device"], 0), row["existing_user_pairs"])
    return sorted(choices.items(), key=lambda item: (-item[1], item[0]))


def wizard(studio, load_inputs, *, read=input, write=print):
    write("SimpAI Studio 用户工作区恢复")
    write("请在服务端使用运行 Studio 的同一个系统账号，并停止 Studio 和生成后端。")
    root = _choose_root(studio, read, write)
    if root is None:
        return 0
    current, admin, devices, users = load_inputs()
    options = {}
    plan = migration.discover(root, current, admin, devices, users)
    if not plan["old_device"] or not plan["migrations"]:
        choices = _device_choices(plan)
        for index, (device, count) in enumerate(choices, 1):
            write(f"  {index}. {device}（{count} 组匹配依据）")
        write("  A. 用同一个管理员账号的旧目录识别   Q. 退出")
        answer = read("选择旧设备，或退出：").strip().lower()
        if answer == "a" and admin:
            folders = sorted(n for n in migration._workspaces(root) if n.startswith(migration.ADMIN_PREFIX)
                             and n != migration.workspace_name(current, admin, admin))
            for index, folder in enumerate(folders, 1):
                write(f"  {index}. {folder}")
            answer = read("仅在旧目录属于当前管理员账号时，选择其编号：").strip()
            if not (answer.isascii() and answer.isdecimal() and 1 <= int(answer) <= len(folders)):
                return 0
            options["anchor"] = (folders[int(answer) - 1], admin)
        elif answer.isascii() and answer.isdecimal() and 1 <= int(answer) <= len(choices):
            options["selected"] = choices[int(answer) - 1][0]
        else:
            return 0
        plan = migration.discover(root, current, admin, devices, users, **options)
    old_device = plan["old_device"]
    former = [item["source"] for item in plan["pending"] if item["reason"] in {
        "former_administrator", "owner_unverified"
    } and item["source"].startswith(migration.ADMIN_PREFIX)]
    if old_device and admin and len(former) == 1:
        name = former[0]
        write(f"发现可能属于原管理员的目录：{name}")
        write("  1. 保留原目录（默认）   2. 确认归属，将它恢复到当前管理员")
        if read("选择：").strip() == "2":
            options = {
                "selected": old_device,
                "anchor": (name, migration.xor_names(migration._identifier(name), old_device)),
                "restore_former_admin": True,
            }
            plan = migration.discover(root, current, admin, devices, users, **options)
    for pair in plan["migrations"]:
        write(f"  {pair['source']} → {pair['target']}")
    for item in plan["pending"]:
        write(f"  保留待核实：{item['source']}（{item['reason']}）")
    write(f"可迁移 {len(plan['migrations'])} 个工作区；待核实 {len(plan['pending'])} 个。")
    if not plan["migrations"]:
        return 0
    write("  1. 服务已停止，执行批量恢复   2. 退出（默认）")
    if read("选择：").strip() != "1":
        write("未执行迁移。")
        return 0
    fresh = migration.discover(root, *load_inputs(), **options)
    if fresh["plan_id"] != plan["plan_id"]:
        write("匹配关系已变化，未执行迁移。请重新打开脚本扫描。")
        return 2
    results = migration.apply_plan(root, fresh)
    copied = sum(item["copied"] for item in results)
    conflicts = sum(len(item["conflicts"]) for item in results)
    errors = sum(len(item["errors"]) for item in results)
    for item in results:
        for path in item["conflicts"]:
            write(f"  保留同名文件或不安全的路径：{item['source']}/{path}")
        for error in item["errors"]:
            write(f"  复制失败：{item['source']}/{error['path']}（{error['error']}）")
    write(f"处理了 {len(results)} 个工作区，复制 {copied} 个文件，{conflicts} 个冲突，{errors} 个错误。")
    return int(bool(conflicts or errors))
