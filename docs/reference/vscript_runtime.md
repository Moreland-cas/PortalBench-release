# PBench VScript 文档

本文档描述 `vscripts/pbench` 当前结构。默认入口加载评测 runtime;可选 label 工具由初始化参数开启。

部署时必须保证游戏内的 `.nut` 与当前仓库一致。同机源码部署推荐只链接
`pbench/` 和 `mapspawn.nut`,保留游戏其他原版脚本;拷贝部署则每次 pull 后
重新同步。链接不会更新游戏 VM 中已加载的脚本,更新后需重启游戏或重新加载
地图并初始化会话。具体命令见[安装手册 §5.1](../installation.md)。

## 目录结构

```text
vscripts/pbench/
  bootstrap.nut          # runtime 加载入口,接收 Python 注入的 canonical map spec
  protocol.nut           # telnet JSON event marker 和 PrintEvent helper
  core.nut               # 日志、JSON、通用 helper
  runtime.nut            # map_id、运行时间、统一 Tick
  control/
    api.nut              # Python 高层控制动作的 VScript 侧 API
    segmentation.nut     # 单次有界观测事务:相机/候选快照与射线查询
  lib/
    source_entity.nut    # Source 实体安全读取、JSON、基础数学
    visibility.nut       # 视锥、trace、portal 可见性
    surface_visibility.nut # 相机裁剪表面采样,连续 VM 本地可见性检查
    console.nut          # targetname、控制台命令、trigger bbox entity 创建
    label.nut            # 可选 F/Q label 工具
  task/
    seen.nut             # first-seen 注册、轮询和事件输出
    progress.nut         # progress 表达式解析和 latch
    effort.nut           # effort 事件统计
    predicate_expr.nut   # 谓词表达式解析
  map/
    entity_registry.nut  # targetname -> classname/category spec 注册表
    loader.nut           # 注册 Python 注入的 seen/trigger/progress/geometry spec
  third_party/
    ppmod.nut
    PCapture.nut
  player/
    player.nut           # 玩家状态
    player_view.nut      # 玩家视角与 logic_measure_movement 生命周期
    player_death.nut     # PCapture death hook 与 player_death 事件
  device/
    registry.nut         # classname -> device Predicate root 映射和动态调用
    plane.nut
    volume.nut
    cube.nut
    monster_box.nut
    button.nut
    pedestal.nut
    laser.nut
    turret.nut
    fizzler.nut
    door.nut
    portal.nut
    catapult.nut
  debug/
    player_input.nut     # 打印玩家按键边沿事件
    portal_debug.nut     # 传送门放置调试输出
```

## 调试玩家输入

可加载独立调试脚本,在 Portal console 里打印玩家按键边沿事件:

```text
script_execute pbench/bootstrap
# 通常由 Python 读取 YAML 后调用 InitBase、分条注册 spec、FinishInit
script_execute pbench/debug/player_input
```

输出示例:

```text
PBench input: shoot_primary pressed t=12.34
PBench input: use pressed t=13.02
PBench input: jump_attempt pressed t=14.18
PBench input: jump fired t=14.18
PBench input: zoom toggle t=15.40
```

该脚本使用 `ppmod.player` 内部的 `game_ui` 监听 `+attack`、`+attack2`、`+jump`、`+duck` 和 WASD,打印“尝试按键/松键”;同时用 `logic_playerproxy` 打印 `OnJump`、`OnDuck`、`OnUnDuck` 这类游戏实际触发事件。`game_ui` 在 Portal 2 中不一定输出 `+use` 和中键缩放,因此脚本会另外临时安装 `bind e +pbench_use` 与 `bind mouse3 pbench_zoom`,先打印再转发 `+use` / `toggle_zoom`。`shoot_primary`/`shoot_secondary` 表示玩家尝试射击,不等同于传送门一定成功放置;成功放置应看 `logic_playerproxy` 的 `OnPrimaryPortalPlaced` / `OnSecondaryPortalPlaced` 或现有 `device/portal.nut` 事件。

## 加载方式

默认 runtime 初始化由 benchmark 生命周期自动完成(`script_execute pbench/bootstrap` 后注入 spec);agent 会话入口:

```text
python -m pbench.cli.run_baseline path/to/experiment.yaml
```

`bootstrap.nut` 本身只定义 `PBench.Bootstrap` 入口,不在 include 时自动加载 runtime 或 map spec。Python 侧读取 `pbench/maps/specs/<workshop>_<map>.yaml`,解析成 canonical spec 后先调用 `PBench.Bootstrap.InitBase(map_id, options)`,再分条调用 `PBench.MapLoader.BeginSpec/Register*Spec/FinishSpec`,最后调用 `PBench.Bootstrap.FinishInit()`。VScript 等待 PlayerView ready,完成第一次 `PBench.Runtime.Tick()` 并启动周期 tick loop 后才发出唯一的最终 `pbench_ready`。这避免 Portal console 单条命令过长,也保证首个 observation 前运行时检测器已经采样。

Python 侧根据同一个逻辑 `map_id` 进入 Portal 地图并加载对应 cfg。例:

```text
map pbench_maps/10704235264380779382/1770609788
```

自动评测会话使用 `python -m pbench.cli.run_baseline`,同样由生命周期在当前地图上完成 VScript 初始化。

## 输出约定

正式评测事件统一使用:

```text
__PBENCH_EVENT_JSON_BEGIN__{...}__PBENCH_EVENT_JSON_END__
```

VScript 侧正式事件统一通过 `PBench.PrintEvent(eventType, extraJson, life_time)`
输出;`map_id` 不作为通用 event 字段输出。`PrintEventJson(json)` 保留给
少量非标准 JSON 输出。

主要事件:

| type | 来源 | 字段 |
| --- | --- | --- |
| `seen` | `PBench.Seen`,首次发现 | `event_type,life_time,seen_entity` |
| `event` | canonical device/world fact,始终供 benchmark 记录 | `event_type,life_time,device,trigger_entity,trigger_function` |
| `predicate` | 显式调用 `PBench.<Device>.Predicate.Print*` | `type,id,time,result,...` |
| `progress` | `PBench.Progress` | `type,id,time,progress_id,effort.{version,sample_hz,path_integral,position_delta_integral,yaw_integral,pitch_integral,sample_count,valid_sample_count,missing_interval_seconds}` |
| `seen_debug` | `PBench.Seen.DebugStatus()` | player/eye/basis 和 seen item 状态 |
| `seen_one_debug` | `PBench.Seen.DebugOne(ref)` | 单个 seen item 的注册、gate、done、resolve 和当前 visible 状态 |
| `seen_class_debug` | `PBench.Seen.DebugClass()` | 指定 classname 实体列表 |

visibility watcher 已删除;`seen` 事件只由 `PBench.Seen` 输出。

`player_death` 同时携带该life结束前的effort快照；`Runtime.SessionTimeJson()`额外返回当前effort,供Python暂停后保存`life.effort_end`。`velocity_trapezoid_v2`的path按引擎速度模长与游戏时间积分,避免把portal坐标跳变作为物理路程；`position_delta_integral`保留原位置差累加以供诊断。

Python 只把命中当前 YAML `triggers` 中精确 targetname/output 组合的原始
`event` 派生为一次性的 benchmark `trigger`,并跨生命去重。派生 trigger
不进入 agent 的结构化事件或 console observation。Debug 默认关闭。

Portal 成功事件仅包含公共时间/类型、`device=portal`、
`trigger_function=OnPlacedSuccessfully` 和 `portal_color`。内部原始事件还携带
`private_relations.placed_on_planes`,Python 用它派生 YAML 中声明的
`OnStartTouchPortal` trigger;agent 投影会显式移除该私有关系和几何标注。
门输出 fully-open/fully-closed 和玩家通过事件;turret 只输出拾取、放下、死亡;
fizzler 只输出 `OnFizzleAllPortals` 和 `OnDissolve`。内部状态维护不受这些打印策略影响。
玩家保留生命和死亡统计,不再采样或输出 damage,也不再生成 damage metric。

公开事件投影保留以上输出筛选、噪声抑制及防重复机制；当前所有 track
统一使用全局匿名事件。模型只接收 `event_type`、累计 `game_time_seconds`、
装置类别 `device`、事件名 `event_name` 和适用时的
`portal_color`。实例名/索引/UID、persistent ID、位置/几何、私有关系及评分
telemetry 不进入模型事件输入；原始 benchmark 日志仍保留这些内部信息。
原始引擎事件中的 `life_time`、`trigger_function` 不直接暴露给模型,字段映射由
`pbench/env/benchmark/observation.py` 完成。匿名化后不合并来自不同实例的相同事件,也不因首次看见而补发历史。

## Runtime API

保留的正式 API:

| 模块 | 职责 |
| --- | --- |
| `PBench.Runtime` | 运行时间、reset、统一 tick |
| `PBench.Seen` | first-seen latch |
| `PBench.Progress` | progress 表达式和 latch |
| `PBench.MapLoader` | map spec 注册和 tick loop |
| `PBench.MapEntity` | targetname/classname/category 注册 |
| `PBench.Device` | classname registry 和 predicate 调用 |
| `PBench.<Device>.Predicate` | progress 可调用谓词 |

当前 classname 映射:

| classname | Predicate root |
| --- | --- |
| `prop_weighted_cube` | `Cube` |
| `prop_monster_box` | `MonsterBox` |
| `npc_portal_turret_floor` | `Turret` |
| `prop_floor_button` / `prop_floor_cube_button` / `prop_floor_ball_button` | `Button` |
| `prop_button` | `Pedestal` |
| `prop_laser_catcher` / `prop_laser_relay` | `Laser` |
| `trigger_portal_cleanser` | `Fizzler` |
| `trigger_catapult` | `FaithPlate` |
| `prop_testchamber_door` | `Door` |
| `prop_portal` | `Portal` |
| `pbench_plane` | `Plane` |
| `pbench_volume` | `Volume` |

## Map Spec

YAML map spec 是纯数据表。`map_id` 可以包含 `/`,例如
`14491172044539487331/1771830870`。Python 会把 YAML 解析成 VScript canonical spec。推荐字段:

| 字段 | 含义 |
| --- | --- |
| `map_id` | map spec id |
| `debug` | 打开 loader/seen/volume 调试输出 |
| `entities` | 真实 Source 实体声明 |
| `geometry` | 自定义几何体,目前支持 `pbench_plane` 和 `pbench_volume` |
| `seen` | first-seen target 列表 |
| `triggers` | Python 从 canonical event 派生的 benchmark 里程碑列表 |
| `progress` | `{index, predicate}` progress latch |
| `tick_interval` | runtime tick 间隔 |

YAML 中 `progress.predicate` 推荐字符串格式:

```text
(plane2, HasPortalOn) & (plane1, HasPortalOn)
```

Python parser 支持 `&`、`|`、`!` 和括号,最终会转成 VScript 需要的 `["and", ...]`、`["or", ...]`、`["not", expr]`。
当前还支持时序形式 `((predicate) for x)` 和 `((predicate2) after (predicate1))`,Python 会归一化成 `["for", seconds, expr]` 和 `["after", current, previous]`,VScript 侧按 progress tick 维护历史状态求值。

## Label API

标注命令、必填 YAML 和快捷键统一见[地图标注](map_specification.md#runtime-registration-and-evaluation)。
VScript 提供 `PBench.Label.ShowPickerInfo()` 与
`PBench.Label.PrintViewRayHitPoint()`；标注脚本独立于默认评测初始化。

## 扩展模块

新增正式模块时:

1. 放入 `device/`、`lib/`、`task/`、`map/` 或框架根目录。
2. 需要 progress 调用时,在 `device/registry.nut` 加入 classname -> root 映射。
3. 在模块中提供 `PBench.<Root>.Predicate.<Method>()`。
4. 在 map spec 的 `entities` 或 `geometry` 中声明 targetname/classname。
5. 非评测功能保持 opt-in;类似 F/Q 标注工具放入 `lib/label.nut` 并通过 init option 开启。
