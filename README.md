# WoWs Automation

自动同步《战舰世界》版本并从游戏资源中提取数据与静态资源（无需安装完整客户端）。

> 本项目基于 [wowsinfo/automation](https://github.com/wowsinfo/automation) 修改而来，在此基础上增加了免完整客户端（WGC CDN 按需拉取）、Rust 版 wowsunpack 解包、输出布局重组、无更新跳过构建以及 SSH 上传等功能。

支持正式服（live）与公开测试服（PT）。所有资源与数据版权归 Wargaming.net 所有。

## 工作原理

```
WGC 清单（版本号） → wgc_client.py 按需拉取最小客户端骨架到 .client/{live,pt}
        ↓
wowsunpack（Rust，现场编译）解包 → GameParams 解码 / 文本解码 / 图标打包 / PNG 压缩
        ↓
out/{live,public_test}/ → 可选 SSH 上传到远程目录
```

- 骨架只包含所需索引、`system_data` / `gui` / `basecontent` / 地图包和 `en`、`zh_sg` 语言文件，不下载 60+ GB 完整客户端。
- 每次运行都会查询 WGC 清单：版本未变时直接跳过下载；版本更新时只补拉新增/变化的文件，并清理上游删除的文件。
- 风格与资源清单均为通配/目录搬运，游戏新增舰船、图标、勋带、剪影、地图等一般无需改代码。

## 环境要求与部署

### 1. Python 依赖

需要 Python 3.8+（建议直接用虚拟环境）：

```bash
python -m venv .env
# Windows
.env/Scripts/python.exe -m pip install -r requirements.txt
# Linux / WSL
.env/bin/python -m pip install -r requirements.txt
```

依赖项：`requests`、`py7zr>=1.0`、`paramiko>=3.0`（SSH 上传用）。

### 2. Rust 与 wowsunpack

解包使用 [wows-toolkit](https://github.com/wows-toolkit/wows-toolkit) 的 `wowsunpack` 命令行程序（Rust 版，不再使用旧的 pip `wowsunpack`）。需要本机有 `cargo`，并把 `wows-toolkit` 源码克隆到本仓库同级目录（或任意位置用环境变量 `WOWS_TOOLKIT_DIR` 指定）：

```bash
git clone https://github.com/wows-toolkit/wows-toolkit ../wows-toolkit
```

编译并安装到 `vendor/wowsunpack/wowsunpack(.exe)`：

```bash
python scripts/build_wowsunpack.py            # 已存在二进制时直接复用
python scripts/build_wowsunpack.py --force    # 重新编译
```

- 如果 `vendor/wowsunpack/` 下缺少二进制，运行主流程时会自动触发编译（首次编译约 10 分钟，缓存到 `.cargo-target/`）。
- 也可以用环境变量 `WOWSUNPACK_BIN=/path/to/wowsunpack` 直接指定现成二进制，跳过编译。
- Linux/WSL：在 Linux 环境下执行同样的编译脚本即可得到 Linux 二进制；`unpack.py`、`generate.py`、上传等其余步骤均为纯 Python，跨平台可用。Windows 编译出的 exe 不能给 Linux 用，反之亦然。

### 3. pngquant（可选）

用于压缩 `assets/` 下的 PNG，缺失时自动跳过、不影响出数据：

- Windows：把 `pngquant.exe` 放到 `pngquant/` 目录。
- Linux：`apt install pngquant`，或把可执行文件放到 `pngquant/pngquant`。

### 4. wgc-download（已内置）

`vendor/wgc_download/` 是 [Monstrofil/wgc-download](https://github.com/Monstrofil/wgc-download) 的 vendored 源码，仓库已自带，一般无需额外操作。需要跟随上游更新时执行：

```bash
python scripts/sync_wgc.py                              # 从 GitHub 拉取最新
python scripts/sync_wgc.py --source ../wgc-download     # 改用本地克隆
python scripts/sync_wgc.py --check                      # 只检查是否有新提交
python scripts/sync_wgc.py --force                      # 强制重写 vendor/
```

当前记录的 commit 见 `vendor/wgc_download/UPSTREAM.json`。

## 使用方法

### 基本运行

```bash
python scripts/run.py                       # 默认只跑正式服，输出到 <repo>/out/live
python scripts/run.py --out D:/dist         # 指定输出根目录，正式服 → D:/dist/live
python scripts/run.py --pt                  # 同时跑正式服 + 测试服
python scripts/run.py --no-live --pt        # 只跑测试服，输出到 <repo>/out/public_test
python scripts/run.py --live --pt --out D:/dist  # 两个都跑 → D:/dist/live 与 D:/dist/public_test
```

- 配置里 `live` / `pt` 两个开关：默认 `live: true`、`pt: false`。
- 两个都启用时按顺序先跑 live 再跑 public_test，分别写入 `out/live` 和 `out/public_test`。
- 客户端骨架同样按服务器隔离：`.client/live` 与 `.client/pt`（自定义 `client` 目录时为其下的 `live/`、`pt/` 子目录）。

首次运行会从 WGC CDN 下载骨架到 `.client/live`（或 `.client/pt`）：

| 分片 | 内容 | 约大小 |
|---|---|---|
| `client` | `system_data`、`gui`、`basecontent` 及其 idx | ~5.6 GB |
| `locale` | `en`、`zh_sg` 的 `global.mo` | 几 MB |
| `sdcontent` | 全部地图包（`spaces_*` / `e15_*` 等）及 idx | ~21.7 GB |

默认全量骨架约 27 GB，可按需裁剪，例如只要数据/图标、不要地图：

```bash
python scripts/wgc_client.py WOWS.WW.PRODUCTION -d .client/live --packages system_data,gui,basecontent
```

之后用 `--no-sync` 跳过版本检查直接使用现有骨架（该模式无法判断版本，会始终重新构建）：

```bash
python scripts/run.py --no-sync
```

### 无更新跳过构建

默认每次运行先查 WGC 清单：

- 有更新（或输出目录缺失、版本标记不匹配、输出选项变化）→ 正常解包/生成并重建输出；
- 无更新且输出目录已包含对应版本标记（`.wows_build.json`）→ 跳过该服务器整个本地解析过程，不重新解包/生成；
- live 与 public_test 的输出目录、客户端骨架、版本标记均各自独立，互不影响；
- `--no-sync` 不查更新，始终执行构建；
- 若已开启上传且该版本此前已成功上传到同一目标（`.wows_upload.json`），无更新时上传也会跳过；之前上传失败则会重试上传。

### 命令行参数

```
python scripts/run.py [--config <path>] [--out <root_dir>]
                      [--live | --no-live] [--pt | --no-pt]
                      [--client <root_dir>]
                      [--no-sync]
                      [--output-gameparams | --no-output-gameparams]
                      [--upload | --no-upload]
                      [--ssh-host <host>] [--ssh-port <port>] [--ssh-retries <n>]
                      [--ssh-user <user>]
                      [--ssh-key <private_key_file>] [--ssh-password <password>]
                      [--ssh-remote-live <remote_dir>] [--ssh-remote-pt <remote_dir>]
```

命令行参数优先于配置文件。

### 配置文件

默认读取仓库根目录的 `config.json`（可用 `--config` 指定其他文件）：

```json
{
  "out": "out",
  "live": true,
  "pt": false,
  "client": "",
  "no_sync": false,
  "output_gameparams": false,
  "upload": false,
  "ssh_host": "",
  "ssh_port": 22,
  "ssh_retries": 3,
  "ssh_user": "",
  "ssh_key": "",
  "ssh_password": "",
  "ssh_remote_live": "",
  "ssh_remote_pt": ""
}
```

| 字段 | 默认 | 说明 |
|---|---|---|
| `out` | `out` | 输出根目录；相对路径按仓库根目录解析，实际输出在 `<out>/live` 与 `<out>/public_test`，每次构建先清空对应子目录 |
| `live` | `true` | 是否处理正式服（`WOWS.WW.PRODUCTION`） |
| `pt` | `false` | 是否处理公开测试服（`WOWS.PT.PRODUCTION`），与 `live` 同时开启时两个都跑 |
| `client` | `.client` | 客户端骨架根目录；实际使用其下 `live/`、`pt/` 子目录，留空默认 `.client` |
| `no_sync` | `false` | 跳过 WGC 版本同步，直接用现有骨架 |
| `output_gameparams` | `false` | 是否把 `GameParams.data` 放进输出目录 |
| `upload` | `false` | SSH 上传总开关 |
| `ssh_host` / `ssh_port` / `ssh_user` | 空 / `22` / 当前系统用户 | SSH 目标 |
| `ssh_retries` | `3` | SSH 上传失败后的重试次数（最多 4 次尝试） |
| `ssh_key` / `ssh_password` | 空 | 私钥文件路径或密码（`ssh_key` 优先） |
| `ssh_remote_live` | 空 | live 输出上传的远程目标目录；留空表示 live 不上传（内容直接上传到该目录，不再追加 `live/`） |
| `ssh_remote_pt` | 空 | public_test 输出上传的远程目标目录；留空表示 PT 不上传（内容直接上传到该目录，不再追加 `public_test/`） |

### SSH 上传（可选，默认关闭）

构建成功后把对应服务器的输出目录内容过 SFTP 递归上传到各自的远程目录：live 上传到 `ssh_remote_live`，PT 上传到 `ssh_remote_pt`（内容直接放在指定目录下，不再追加 `live/` 或 `public_test/`；自动建目录、覆盖同名文件，不删除远程多余旧文件）：

```bash
# 只跑 live 并上传到指定目录
python scripts/run.py --upload \
  --ssh-host example.com --ssh-user deploy --ssh-port 22 \
  --ssh-key ~/.ssh/id_ed25519 --ssh-remote-live /var/www/wows-live

# 也可写在 config.json 的 ssh_* 字段，之后直接 python scripts/run.py
# 如配置里开了 upload，可临时用 --no-upload 关闭

# 两个服务器同时跑，分别上传到不同目录
python scripts/run.py --pt --upload \
  --ssh-host example.com --ssh-user deploy \
  --ssh-key ~/.ssh/id_ed25519 \
  --ssh-remote-live /var/www/wows-live --ssh-remote-pt /var/www/wows-pt

# 两个服务器同时跑，但只上传 live（ssh_remote_pt 留空即不上传 PT）
python scripts/run.py --pt --upload \
  --ssh-host example.com --ssh-user deploy \
  --ssh-key ~/.ssh/id_ed25519 --ssh-remote-live /var/www/wows-live
```

`upload` 是总开关（默认关闭）。开启后，`ssh_remote_live` / `ssh_remote_pt` 哪个为空，对应的服务器就不上传；两者都非空时分别上传到各自目录。只要至少一个启用中的服务器配置了远程目录，就必须提供 `ssh_host`（命令行或配置均可），否则启动前直接报错退出。指定 `ssh_key` 时只使用该私钥；不指定则使用 `ssh_password`，再否则走系统 SSH agent/默认密钥。首次连接自动接受主机密钥（`AutoAddPolicy`）。

上传失败会自动重试，默认失败后再重试 3 次（即最多 4 次尝试，间隔 5 秒），可通过 `ssh_retries` 或 `--ssh-retries` 调整。全部尝试都失败时本次运行以非零状态退出，且不会写入上传完成标记，下次运行会再次尝试上传。

## 输出结构

`scripts/run.py` 写入配置的 `out` 根目录下（默认 `<repo>/out`），按服务器分两个子目录：

```
out/
  live/         正式服输出（仅在 live 启用时生成/更新）
  public_test/  测试服输出（仅在 pt 启用时生成/更新）
```

每个子目录内部结构相同（每次构建先清空对应子目录）：

```
assets/            achievements/ ammo/ camouflages/ consumables/ flags/
                   modules/ permoflages/ ships/ skills/ upgrades/
battle_hud/        buff/ icon_frag/
minimap-type/      plane/ (own_tactical_map.png + airsupport/ consumables/ controllable/)
ribbons/           ribbon_*.png + subribbons/
ship-silhouettes/  <shipIndex>.png
spaces_map/<space>/ space.settings, minimap.png, minimap_water.png, screen.png,
                   underwater.png, macro.png
lang/              en.json.zst, zh_sg.json.zst（按语言分文件，zstd 压缩）
scripts/
constants/
```

- `GameParams.data` 仅在 `output_gameparams` 为 `true`（或传 `--output-gameparams`）时输出，默认不输出。
- `wowsinfo.json`、`camoboost.json`、`dog_tag.json` 等中间产物留在 `scripts/` 工作目录，不进入输出目录。
- `.wows_build.json` / `.wows_upload.json` 是位于输出目录内的构建/上传状态标记，仅用于跳过无更新时的重复执行，上传时会自动跳过 `.wows_*` 文件。

## 目录说明

| 路径 | 说明 |
|---|---|
| `.client/` | 客户端骨架缓存，按服务器隔离为 `live/` 与 `pt/`，已 gitignore |
| `out/` | 默认输出根目录，下面分 `live/` 与 `public_test/`，已 gitignore |
| `.cargo-target/` | Rust 编译缓存，已 gitignore |
| `vendor/wgc_download/` | wgc-download 源码，随仓库提交 |
| `vendor/wowsunpack/` | 编译出的 wowsunpack 二进制，已 gitignore |
| `pngquant/` | 可选 PNG 压缩工具 |
| `logs/` | 按日期记录的运行日志 |
