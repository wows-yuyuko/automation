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

### 4. xdelta3（增量更新用）
默认开启 WGC 增量更新（librsync `.rdiff` 由纯 Python 实现，无需额外工具）；补丁里的 `.xdiff`（xdelta3/VCDIFF）需要 xdelta3：

- `vendor/bin/win64/xdelta3.exe` 已随仓库提供（Windows）
- Linux：`apt install xdelta3`（或设置环境变量 `XDELTA3_BIN` 指向二进制）
- 找不到 xdelta3 时会自动回退为全量下载，不影响出数据

### 5. wgc-download（已内置）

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
python scripts/run.py                          # 默认配置：只跑 live，输出 out/live
python scripts/run.py --out D:/dist            # 输出根目录覆盖：live → D:/dist/live，pt → D:/dist/public_test
python scripts/run.py --pt                     # 同时跑 live + public_test
python scripts/run.py --no-live --pt           # 只跑 public_test，输出 out/public_test
```

- 正式服与测试服各有独立配置文件：`config.live.json`、`config.pt.json`（可用 `--config-live` / `--config-pt` 指定其他路径）。
- 每份配置里的 `enabled` 决定是否执行该服务器（默认 live 为 `true`、pt 为 `false`）；命令行 `--live` / `--no-live` / `--pt` / `--no-pt` 可临时覆盖。
- 两份配置完全独立：`out`、`client`、`download_models`、shipdata、SSH 上传目标等都可以分别设置。
- 两个都启用时按顺序先跑 live 再跑 public_test。

首次运行会从 WGC CDN 下载骨架到对应 `client` 目录（默认 `.client/live` / `.client/pt`）：

| 分片 | 内容 | 约大小 |
|---|---|---|
| `client` | `system_data`、`gui`、`basecontent` 及其 idx | ~5.6 GB |
| `locale` | `en`、`zh_sg` 的 `global.mo` | 几 MB |
| `sdcontent` | 全部地图包（`spaces_*` / `e15_*` 等）及 idx | ~21.7 GB |

默认全量骨架约 27 GB。此外骨架始终会额外下载 `bin/<build>/res/scripts.zip`（约 55 MB，客户端脚本包），位置在 `.client/<live|pt>/bin/<build>/res/scripts.zip`。

#### 下载模型文件开关（`download_models`）

在对应的 `config.live.json` / `config.pt.json` 中设置 `"download_models": true`（或命令行 `--download-models-live` / `--download-models-pt`）后，会额外下载 `wows-exporter-3dmodel` 导出舰船所需的模型资源：

| 下载内容 | 说明 |
|---|---|
| 全部 `vehicles*` 包（`vehicles_level*`、`vehicles_exteriors`、`vehicles_pve`、`z_vehicles_events`） | 舰船/挂载的 `.geometry`、`.dd0/.dd1/.dd2/.dds` 贴图、`.anim/.seq/.ssm` 等，约 47.9 GB |
| `camouflage_0001.pkg` | `content/gameplay/common` 下通用/涂装贴图，约 0.8 GB |
| 上述包对应的全部 `.idx` | 导出器建 VFS 文件树需要；同时保证每个 idx 都有对应 pkg（避免 wowsunpack 遇到缺失包卡住） |
| `basecontent_0001.pkg` | 已在默认包中（公共/挂载模型，约 2.9 GB） |
| `system_data_0001.pkg` | 已在默认包中（`assets.bin`、`GameParams.data`、`camouflages.xml`） |

开启后不论正式服还是测试服，只会下载所选服务器对应的一套；不会下载 `sound` / `crates` / `particles` / `mesh` 等舰船导出不需要的包。关闭该开关后，下次同步会把这些模型文件从骨架中移除。

也可以单独用 `wgc_client.py` 裁骨架：

```bash
python scripts/wgc_client.py WOWS.WW.PRODUCTION -d .client/live --packages system_data,gui,basecontent --download-models
```

之后用 `--no-sync` 跳过版本检查直接使用现有骨架（该模式无法判断版本，会始终重新构建）：

```bash
python scripts/run.py --no-sync
```

#### 增量更新（`incremental`，默认开启）

`wgc_client.py` 每次同步时会把本地骨架的版本号（`.wgc_client.json` 的 `version`）作为 `{part}_current_version` 传给 WGC 的 `patches_chain` 接口，拿到 `version_from -> version_to` 的补丁链，并只处理需要的条目：

- 补丁条目形如 `res_packages/<pkg>.<旧版本>.rdiff`（librsync delta）或 `.xdiff`（xdelta3/VCDIFF），会应用到本地对应旧 `.pkg` 上重建新版 `.pkg`；
- 新增文件（如新地图包 `spaces_*.pkg`、更新后的 `idx`、`global.mo`）作为完整条目直接写入；
- 与我们的包选集无关的条目（dll、sound、vehicles 等）直接跳过，不下载；
- 全部步骤完成后，用新的完整归档索引核对每个预期文件存在且大小一致；校验不通过、缺少可用补丁链或应用失败时自动**回退为全量下载**（按大小跳过未变文件），不会中断流程。

实测（live 15.10 → 15.11）本骨架需要的补丁条目约 2.5GB，而全量约 27GB；只有全新地图包和无法差分的文件才会整包下载。关闭增量：`--no-incremental` 或配置 `"incremental": false`。

### 无更新跳过构建

默认每次运行先查 WGC 清单：

- 有更新（或输出目录缺失、版本标记不匹配）→ 正常解包/生成并重建输出；
- 无更新且输出目录已包含对应版本标记（`wows_build.json`）→ 跳过该服务器整个本地解析过程，不重新解包/生成；
- live 与 public_test 的配置文件、输出目录、客户端骨架、版本标记均完全独立；
- `--no-sync` 不查更新，始终执行构建；
- 若已开启上传且该版本此前已成功上传到同一目标（`.wows_upload.json`），无更新时上传也会跳过；之前上传失败则会重试上传。

### 命令行参数

```
python scripts/run.py [--config-live <path>] [--config-pt <path>]
                      [--out <root_dir>] [--live | --no-live] [--pt | --no-pt]
                      [--client <root_dir>] [--no-sync] [--no-incremental]
                      [--download-models-live | --no-download-models-live]
                      [--download-models-pt | --no-download-models-pt]
                      [--shipdata-live | --no-shipdata-live]
                      [--shipdata-pt | --no-shipdata-pt]
                      [--upload | --no-upload]
                      [--upload-gameparams | --no-upload-gameparams]
                      [--ssh-host <host>] [--ssh-port <port>] [--ssh-retries <n>]
                      [--ssh-user <user>]
                      [--ssh-key <private_key_file>] [--ssh-password <password>]
                      [--ssh-remote-replay-live <path>] [--ssh-remote-web-live <path>]
                      [--ssh-remote-3dmodel-live <path>] [--ssh-remote-ship-changes-live <path>]
                      [--ssh-remote-replay-pt <path>] [--ssh-remote-web-pt <path>]
                      [--ssh-remote-3dmodel-pt <path>] [--ssh-remote-ship-changes-pt <path>]
```

命令行参数优先于对应的配置文件。`--out` / `--client` 是兼容的根目录覆盖：`--out D:/dist` → live 为 `D:/dist/live`、pt 为 `D:/dist/public_test`。

### 配置文件

正式服与测试服各自独立读取：

- `config.live.json`（默认）
- `config.pt.json`（默认）

```json
{
  "enabled": true,
  "out": "out/live",
  "client": ".client/live",
  "no_sync": false,
  "incremental": true,
  "download_models": false,
  "shipdata": true,
  "upload": false,
  "upload_gameparams": false,
  "ssh_host": "",
  "ssh_port": 22,
  "ssh_retries": 3,
  "ssh_user": "",
  "ssh_key": "",
  "ssh_password": "",
  "ssh_remote_replay": "",
  "ssh_remote_web": "",
  "ssh_remote_3dmodel": "",
  "ssh_remote_ship_changes": ""
}
```

`config.pt.json` 默认 `"enabled": false`、`"out": "out/public_test"`、`"client": ".client/pt"`，其余字段默认值相同。

| 字段 | 默认 | 说明 |
|---|---|---|
| `enabled` | live `true` / pt `false` | 是否执行该服务器 |
| `out` | `out/live` / `out/public_test` | 该服务器的输出目录（相对路径按仓库根目录解析），每次构建先清空 |
| `client` | `.client/live` / `.client/pt` | 该服务器的客户端骨架目录（相对路径按仓库根目录解析） |
| `no_sync` | `false` | 跳过 WGC 版本同步，直接用现有骨架 |
| `incremental` | `true` | 版本更新时优先使用 WGC 补丁链增量重建包，失败自动回退全量 |
| `download_models` | `false` | 是否额外下载 `wows-exporter-3dmodel` 需要的模型包（vehicles/camouflage/basecontent 及对应 idx） |
| `shipdata` | `true` | 构建完成后是否调用根目录 shipdata jar 输出战舰信息（固定输出到 `web/wows-info/`） |
| `upload` | `false` | 该服务器的 SSH 上传开关 |
| `upload_gameparams` | `false` | SSH 上传时是否包含 `GameParams.data`（仅在上传开启时生效） |
| `upload_web_only_shipdata` | `false` | 为 `true` 时 web 模块只上传 `web/wows-info/`（shipdata）内容，不传其余静态资源 |
| `ssh_host` / `ssh_port` / `ssh_user` | 空 / `22` / 当前系统用户 | SSH 目标 |
| `ssh_retries` | `3` | SSH 上传失败后的重试次数（最多 4 次尝试） |
| `ssh_key` / `ssh_password` | 空 | 私钥文件路径或密码（`ssh_key` 优先） |
| `ssh_remote_replay` | 空 | replay 上传根目录；实际上传到 `<ssh_remote_replay>/<版本>/`（保留版本号目录）；留空不传 |
| `ssh_remote_web` | 空 | `web/` 内容的上传目标目录；留空不传 |
| `ssh_remote_3dmodel` | 空 | `3dmodel/` 内容的上传目标目录；留空不传 |
| `ssh_remote_ship_changes` | 空 | `out/ship-changes.json` 的上传路径：一般填 web 根目录（目录则保留文件名），也可填以 `.json` 结尾的完整文件路径；留空不传 |

### SSH 上传（可选，默认关闭）

在对应配置里设置 `upload: true`，并按需填写四个模块各自的上传路径（`ssh_remote_replay` / `ssh_remote_web` / `ssh_remote_3dmodel` / `ssh_remote_ship_changes`），或命令行覆盖。每个模块独立判断、留空则不传：

- `ssh_remote_replay`：把当前版本 `replay/<version>/` 上传到 `<ssh_remote_replay>/<version>/`（保留版本号目录，内容含 `constants.json`、`scripts/`、`spaces/`、`wowsinfo.json` 等；`GameParams.data` 是否上传由 `upload_gameparams` 控制）
- `ssh_remote_web`：上传 `web/` 内容（静态资源、`wows-info/` 等）；若该服务器设置 `upload_web_only_shipdata: true`，则只上传 `web/wows-info/` 内容（如 PT 只传 shipdata）
- `ssh_remote_3dmodel`：上传 `3dmodel/` 内容
- `ssh_remote_ship_changes`：上传 `out/ship-changes.json`；填目录（如 `/data/wows`）则放到该目录下并保留文件名，填以 `.json` 结尾的路径（如 `/data/wows/ship-changes.json`）则作为完整目标文件路径

```bash
# 只跑 live 并上传各模块到指定路径
python scripts/run.py --upload \
  --ssh-host example.com --ssh-user deploy --ssh-port 22 \
  --ssh-key ~/.ssh/id_ed25519 \
  --ssh-remote-replay-live /data/wows/live/replay \
  --ssh-remote-web-live /var/www/wows-live \
  --ssh-remote-3dmodel-live /data/wows/live/3dmodel \
  --ssh-remote-ship-changes-live /data/wows/live/ship-changes.json

# pt 用对应 -pt 参数；不想传的模块留空即可
python scripts/run.py --pt --upload \
  --ssh-host example.com --ssh-user deploy --ssh-key ~/.ssh/id_ed25519 \
  --ssh-remote-web-pt /var/www/wows-pt
```

目录上传会先把本次需上传的文件（新增/变化）本地打包成 zip，通过一次 SFTP 传输后在远端 `unzip` 解压到目标目录（单文件如 `ship-changes.json`、`wows_build.json` 仍直接上传）。上传顺序：先 web 静态资源（不含 `wows_build.json`）、再 `ship-changes.json`，最后上传 `web/wows_build.json`（版本号文件）；`ship-changes.json` 与 `wows_build.json` 固定最后上传。上传前会计算每个文件的 SHA-256 并与状态文件比较，仅上传新增或内容变化的文件；每个模块独立状态文件位于对应 `out` 目录的上一级 `.wows_upload_state/<live|pt>-<replay|web|3dmodel|ship_changes>.json`（默认 `out/.wows_upload_state/`）。某个模块的远程路径、主机、端口或用户变化时该模块会重新上传全部文件；无变化时不会建立 SSH 连接。

上传失败会自动重试，默认失败后再重试 3 次（间隔 5 秒），可通过 `ssh_retries` / `--ssh-retries` 调整；全部失败时本次运行以非零状态退出，且不写入上传完成标记，下次会继续重试。指定 `ssh_key` 时只使用该私钥；不指定则使用 `ssh_password`，再否则走系统 SSH agent/默认密钥。首次连接自动接受主机密钥（`AutoAddPolicy`）。

### 输出战舰信息（shipdata，默认开启）

默认 `shipdata: true`，每次该服务器的提取流程结束会调用仓库根目录的 `wows-replay-wg-shipdata-1.0.0-SNAPSHOT.jar`（`ShipDataCli`）把 `GameParams.data`（`replay/<版本>/GameParams.data`）编译成战舰信息（`manifest.json`、`ships/`、`meta/`），固定输出到 `web/wows-info/`（即 `/static/wows-info/...`，无需配置输出目录）：

```bash
# 默认已开启；需要关闭时：
python scripts/run.py --no-shipdata-live --no-shipdata-pt
```

- 需要在系统 `PATH`、`JAVA_HOME` 或 `JAVA_BIN` 中提供 Java 25+ 运行时。
- 当前根目录的 shipdata jar 是薄 jar，依赖 jar 放在根目录 `lib/`（`wows-replay-wg-core` 与 Jackson），运行时一起加入 classpath；如果换成自带依赖的 fat jar 也不影响。

### 生成 constants.json（自动）

同步客户端后如果骨架里存在 `bin/<build>/res/scripts.zip`，会自动调用仓库下的 `wows-sandbox-build-constants/`（`build_constants.py` + 编译好的 `wows_shell`）从该 `scripts.zip` 生成常量，输出固定命名为对应服务器 `replay/<版本>/constants.json`（即 `out/live/replay/<版本>/constants.json`、`out/public_test/replay/<版本>/constants.json`；临时写 `constants.json.tmp` 校验后原子替换）：

- 项目目录查找顺序：环境变量 `WOWS_CONSTANTS_PROJECT` → `<repo>/wows-sandbox-build-constants` → `<repo>/../wows-sandbox-build-constants`；找不到或 `build/wows-sandbox/wows_shell` 缺失时打印提示并跳过，不影响主流程。
- 生成记录保存在 `out/.wows_constants.json`（按 live/pt 分别记录 build 与 scripts.zip 的大小/mtime），同版本重复运行会跳过；`scripts.zip` 更新（游戏发新版本）后重新生成并覆盖对应输出目录的 `constants.json`。
- 输出目录被重建（build_output 清空）后会重新生成。
- 需要可运行对应平台的 `wows_shell`（Linux 服务器上已编译好；Windows 本地无法直接执行 Linux 版 `wows_shell`，会跳过并记录日志，除非提供 Windows/WSL 可用的 shell）。

### 战舰改动对比（自动）

当 live 与 pt 同时启用且都开启 `shipdata` 时，流程结束会对比两边的 `web/wows-info/ships/<shipId>.json`（按文件内容哈希，单边缺失也算改动），在输出根目录生成 `out/ship-changes.json`：

```json
[
  { "shipId": 3246831056, "changed": true },
  { "shipId": 4292851696, "changed": false }
]
```

按 `shipId` 升序排列，仅包含 `shipId` 与 `changed` 两个字段。

## 输出结构

每个服务器的配置 `out` 各自指向一个输出目录（默认 `out/live` 与 `out/public_test`）：

```
out/
  live/         正式服输出
  public_test/  测试服输出
  ship-changes.json  双服均开启 shipdata 时生成的战舰改动对比
```

每个输出目录内部按模块分为 `replay/`、`web/`、`3dmodel/` 三个文件夹（每次构建先清空对应输出目录）：

```
out/live/
  wows_build.json               构建标记（version / built_at）
  replay/
    <version>/                   wows_build.json 里的 version（如 15.11.0.0.13699633）
      GameParams.data            始终输出；是否随 SSH 上传由 upload_gameparams 控制（默认不上传）
      constants.json             由 scripts.zip 自动生成
      constants/                 常量 XML（gui/data/constants）
      scripts/                   实体定义（entities.xml / entity_defs/ ...）
      spaces/<space>/space.settings
      wowsinfo.json              精简版 wowsinfo（仅 replay 解析所需字段，与 constants.json 同级）
  web/
    wows_build.json             与输出根同名标记的副本（web 前端读取 /static/wows_build.json）
    assets/                      achievements/ ammo/ camouflages/ consumables/ flags/
                                 modules/ permoflages/ ships/ skills/ upgrades/
    battle_hud/                  buff/ icon_frag/
    minimap-type/                plane/ (own_tactical_map.png + airsupport/ consumables/ controllable/)
    ribbons/                     ribbon_*.png + subribbons/
    ship-silhouettes/            <shipIndex>.png
    spaces_map/<space>/          minimap.png, minimap_water.png, screen.png, underwater.png, macro.png
    lang/                        en.json.zst, zh_sg.json.zst（按语言分文件，zstd 压缩）
    wows-info/                   shipdata 输出（manifest.json、ships/、meta/，开启 shipdata 时生成）
  3dmodel/                       预留（3D 模型输出，后续定义）
```

- `replay/<version>/wowsinfo.json` 是完整 `wowsinfo.json` 的精简投影，只保留 wows-replay-wg `WowsInfo` 解析的字段：`ships`（type/consumables）、`modernizations`（id/name/icon）、`abilities`（nation/name/id/icon/filter/type/abilities[].logic）、`exteriors`（id/type/icon/name）、`skills`（skillType/name/description）、`aircrafts`（id/type/nation/name/bombName）、`projectiles`（ammoType）。
- `wowsinfo.json`（完整版）、`camoboost.json`、`dog_tag.json` 等中间产物留在 `scripts/` 工作目录，不进入输出目录。
- `wows_build.json` 是构建状态标记（输出根与 `web/` 各一份，会随上传）；`.wows_upload.json` 是上传状态标记，上传时自动跳过。

## 目录说明

| 路径 | 说明 |
|---|---|
| `config.live.json` / `config.pt.json` | 正式服 / 测试服独立配置文件 |
| `.client/` | 客户端骨架缓存，按服务器隔离为 `live/` 与 `pt/`，已 gitignore |
| `out/` | 默认输出根目录，下面分 `live/` 与 `public_test/`，已 gitignore |
| `lib/` | shipdata jar 运行所需的依赖 jar（根目录 jar 为薄 jar 时需要） |
| `wows-sandbox-build-constants/` | constants.json 生成项目（含编译好的 `build/wows-sandbox/wows_shell`），服务器上部署此目录 |
| `constants.json` | 由 `scripts.zip` 自动生成的常量文件，位于各服务器 `replay/<版本>/constants.json` |
| `.cargo-target/` | Rust 编译缓存，已 gitignore |
| `vendor/wgc_download/` | wgc-download 源码，随仓库提交 |
| `vendor/wowsunpack/` | 编译出的 wowsunpack 二进制，已 gitignore |
| `pngquant/` | 可选 PNG 压缩工具 |
| `logs/` | 按日期记录的运行日志 |
