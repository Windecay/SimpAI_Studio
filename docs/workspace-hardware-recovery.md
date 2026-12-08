# 换硬件后恢复用户工作区

Windows 系统盘迁移、主机身份变化后，旧版 Studio 可能为同一账号打开一个新的用户目录。只要旧目录还在，可以在服务端批量恢复。启动日志会提示发现旧工作区；扫描和迁移都在服务端命令行执行，不需要启动 Web 界面或模型。

Windows 上，停止 Studio 和生成后端后，在新版 `SimpAI_Studio` 文件夹中双击 `Recover-Workspaces.bat`。脚本会列出附近的用户目录，也可以输入服务端自定义的用户目录。选定目录后会自动扫描，确认清单即可批量恢复。不用手动填 `plan_id`。无法唯一识别旧设备时，脚本会让你选择。

以下是用于自动化或需要指定身份备份位置时的命令行用法。

1. 停止使用同一 `users` 目录的 Studio 和生成后端。保留原数据，并确认待恢复的旧目录和当前运行使用的新目录都在实际的 `users` 目录下。以下命令在 Studio 程序目录执行。将 Python 路径和 `D:\实际数据\users` 换成服务端实际路径；使用与 Studio 相同的操作系统账号和程序目录。

   ```powershell
   $python = '..\python_embeded\python.exe'
   $users = 'D:\实际数据\users'
   $options = @('--userhome-path', $users)
   & $python -s entry_without_update.py --workspace-recovery scan @options
   ```

2. 查看 `migrations`（待迁移）和 `pending`（需核实）。程序会在 Studio 原有的身份目录查找公有 `.did` 声明；也可传 `--old-claims` 指定备份中的声明目录，无需复制或提交口令、私钥或 token。只保留了旧、新工作区时，程序也会比较多组普通用户的新旧目录。只有一个设备候选时，会直接列出待迁移清单；有多个候选时，从 `candidates` 或 `suggested_devices` 选定设备，重新执行扫描：

   ```powershell
   $options += @('--old-device-did', '<候选设备 DID>')
   & $python -s entry_without_update.py --workspace-recovery scan @options
   ```

   管理员仍是同一账号时，也可用 `--old-admin-folder <旧管理员文件夹名> --same-admin` 来识别旧设备，替代上面的 `--old-device-did`。管理员 DID 已换时，使用 `--old-admin-folder <旧目录名> --old-admin-did <原账号 DID>`，或同时提供 `--old-admin-folder` 和已核实的 `--old-device-did`。只有明确要把该旧管理员工作区交给现任管理员时，才额外加 `--restore-former-admin`。有其他设备的遗留目录时，请分批处理。

3. 用相同的参数和最后一次扫描的 `plan_id` 执行。此操作对已匹配的账号批量复制，保留原目录。同名文件内容一致会跳过，不一致会列入 `conflicts`；数据库不会合并。扫描后的匹配关系变化时，需重新取得计划编号。

   ```powershell
   & $python -s entry_without_update.py --workspace-recovery apply @options --recovery-plan '<plan_id>'
   ```

4. 检查 `results` 的冲突和错误，重启 Studio 后抽查几个实际用户的作品、项目和预置。图库数据库若已在新目录创建，旧库仍在源目录；重新扫描图库可以索引已复制的作品，但不会把旧收藏夹和新库合并。中断后可重新扫描并继续。

恢复的是用户工作区内的文件。账户审批、管理员权限、由节点身份保护的设置和 Studio 签发的推理 Key 留在各自的身份或授权库内，迁移不会授予权限或延续旧 Key。系统身份已重置时，账户接入和推理 Key 需要分别处理。旧账号既无可信身份记录、新目录也未出现时，仅凭目录名无法可靠确定归属，程序会保留原数据。
