# 合并前核对迁移脚本

在工程根目录运行，显式列出要比较的工作树。以下命令使用项目的 Python 3.12 环境，工具只依赖标准库。

```sh
.venv-app/bin/python -B -m tools.migration_check . ../other-worktree-a ../other-worktree-b
```

程序直接读取各工程 `apps/server/erp/migrations/` 下 `platform` 和 `biz` 两个子目录中的 `*.sql`，包括尚未提交的文件。它不会调用 Git、连接数据库、执行 SQL 或改写脚本。只比较显式给出的工程，可传单个目录检查合并后的结果。

- 需要机器可读的报告时加 `--json`。每个文件都列出来源、内容摘要、差异类型及所属库。
- 若迁移目录布局不同，可用 `--migrations-dir` 指定各工程内相同的相对路径。只含一个库的目录也能检查。读不到目录、没有找到任何脚本或符号链接指向工程外时会报输入错误。

## 如何判断差异

两类库独立比较。相同库中的同名脚本按文件字节计算 SHA-256 摘要。内容相同就合并展示，内容不同就报错，并标出各个版本来自哪些工作树。

编号取文件名开头的数字。例如 `003` 和 `0003` 都代表编号 3。同库同编号的不同文件名会产生一组提示。

`apps/server/erp/db.py` 中的 `migrate()` 按完整文件名排序，把执行过的文件名写入 `schema_version.name`。因此重号本身不会导致某个脚本被跳过。以下例为准，新库会依次执行 bundles、portal、reminder。如果旧库已经运行过 reminder，下一次升级只补跑前两个。合并前应同时核对这两种顺序下的依赖。已执行的文件改名后可能被当作新脚本再次执行，工具不会自动调整编号。

## 复现重号提示

这组三个合成工程包含两份相同的 `0002_devices.sql` 和三个不同的 `0003_*.sql`。业务库中编号 0003 的脚本独立处理。

```sh
.venv-app/bin/python -B -m tools.migration_check \
  tools/migration_check/tests/fixtures/tree_reminder \
  tools/migration_check/tests/fixtures/tree_bundles \
  tools/migration_check/tests/fixtures/tree_portal
```

这条命令返回 `2`，输出如下。

```text
检查来源
  - tree_reminder (tools/migration_check/tests/fixtures/tree_reminder)
  - tree_bundles (tools/migration_check/tests/fixtures/tree_bundles)
  - tree_portal (tools/migration_check/tests/fixtures/tree_portal)

[platform]
库        编号  文件名             来源                                      差异类型
--------  ----  -----------------  ----------------------------------------  --------------------
platform  0001  0001_init.sql      tree_reminder, tree_bundles, tree_portal  同名同内容
platform  0002  0002_devices.sql   tree_reminder, tree_bundles               同名同内容
platform  0003  0003_bundles.sql   tree_bundles                              同库同编号不同文件名
platform  0003  0003_portal.sql    tree_portal                               同库同编号不同文件名
platform  0003  0003_reminder.sql  tree_reminder                             同库同编号不同文件名

[biz]
库   编号  文件名             来源                                      差异类型
---  ----  -----------------  ----------------------------------------  ----------
biz  0001  0001_init.sql      tree_reminder, tree_bundles, tree_portal  同名同内容
biz  0003  0003_biz_note.sql  tree_reminder                             单来源

顺序核对提示（共 1 组）
  1. [platform] 编号 0003 存在 3 个不同文件名
     - 0003_bundles.sql  来源 tree_bundles
     - 0003_portal.sql  来源 tree_portal
     - 0003_reminder.sql  来源 tree_reminder
     若均未执行，文件名顺序为 0003_bundles.sql -> 0003_portal.sql -> 0003_reminder.sql。执行记录以完整文件名为准，请核对依赖顺序。

已检查 3 个来源，发现 0 处错误，1 组顺序核对提示（退出码 2）。
```

## 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 检查完成，没有内容冲突或顺序提示 |
| `1` | 同库同名文件内容不同，或 SQL 文件缺少数字编号。即使同时有顺序提示，仍返回 1 |
| `2` | 只有同库同编号不同文件名的提示，需核对执行顺序 |
| `3` | 参数或输入有误，未完成检查。错误信息写入标准错误流 |

## 运行测试

```sh
.venv-app/bin/python -B -m unittest discover -s tools/migration_check/tests -v
```
