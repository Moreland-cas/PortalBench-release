# PBench Map Spec

YAML map spec 描述一张 Portal 地图中需要监控的实体、几何区域、触发器、完成条件和 progress milestones。Python 会把 YAML 解析成 canonical spec;VScript 只接收运行时需要的部分。

## 顶层字段

```yaml
schema_version: 1
map_id: 14491172044539487331/1771830870
tick_interval: 0.1

entities: {}
geometry: {}
seen_gate: {}
seen: []
triggers: []
finish: {}
progress: []
```

- `map_id`: 必须匹配当前 session map id,格式通常为 `<workshop>/<map>`。
- `source_map_id`: 可选,覆盖实际传给 Source 引擎 `map` 命令的地图路径;未指定时使用 `pbench_maps/<map_id>`。
- `tick_interval`: VScript runtime tick 间隔,默认 `0.1`。
- `entities`: Source 实体别名表。
- `geometry`: PBench 自定义几何体,目前支持 `plane` 和 `volume`。
- `seen_gate`: 可选的 seen 全局门控;第一次满足后会锁存,之后即使门重新关闭也不会再挡住 `seen`。
- `seen`: 首次看到后需要记录的 entity/geometry 列表;可见性在每次 agent 获取 observation 时与交付帧同一位姿评估,不随周期 tick 采样,动作中途扫过的实体不计入。
- `triggers`: 需要连接的 Source output。
- `finish`: 关卡完成事件。
- `progress`: 严格递增的关键状态 milestones。
- `plan`: 中文参考解法,保留原始标注。
- `plan_english`: 对应的英文参考解法,使用与 `plan` 相同的 `{alias}` 对象引用;加载时会保留两个字段。`agent_input.solution_language: zh`(默认)选择 `plan`,`en` 选择 `plan_english`。模型仍只接收一个 `plan` 字符串,所选语言缺失时启动失败,不自动回退。
- `analysis`: 可选的离线论文分析标注,采用下文规定的五个规则族、五个执行约束和局部依赖链；不作为模型输入。
- `static_graph`: 可选的离线对象因果关系文本,与解法的规则依赖链不同,不要求每张地图填写。

英文 plan 与 general prompt 统一使用 Repulsion Gel、Propulsion Gel、Conversion Gel、Cleansing Gel、Excursion Funnel、Hard Light Bridge、Aerial Faith Plate 和 Fizzler(Emancipation Grill)。`grating` 指金属栅格屏障,`glass barrier` 指实体玻璃屏障;两者不可混用,尤其要区分 portal 射击能否穿过。Propulsion Gel 的常用别名为 Speed Gel,Repulsion Gel 的常用别名为 Bounce Gel;旧地图 alias 和中文 plan 中可能保留这些别名。现有 alias、`semantic_class`、动作名和 Source 实体标识符保持不变。

## 引用和别名

`entities` / `geometry` 的 key 是 YAML 内部别名,后续字段优先使用别名:

```yaml
entities:
  weighted_cube:
    targetname: cubedropper14383-cube_dropper_box
    classname: prop_weighted_cube
    entity_index: 42
```

Python normalize 时会把别名解析成真实 `targetname`。`entity_index` 是可选的当前地图实体索引,主要用于没有 `targetname` 的实体以及调试;两者同时存在时仍优先使用稳定的 `targetname`。所有 `seen`、`triggers`、`finish`、`predicate` 参数中的对象引用都应该先在 `entities` 或 `geometry` 中声明。

## 常见实体命名和 Classname

`entities` 的 key 是 spec 内部 alias,可以按任务语义命名,例如 `weighted_cube`、`pedestal_button`、`floor_button`、`entrance_door`。`classname` 应写 Source 实体的真实 classname;VScript 的 `vscripts/pbench/device/*.nut` 会按这些 classname 查找实体、连接 outputs、维护 predicate 状态。

常见对应关系:

| spec 常用 alias 示例                                            | VScript device   | Source classname          | 说明                                                                  |
| ----------------------------------------------------------- | ---------------- | ------------------------- | ------------------------------------------------------------------- |
| `weighted_cube`, `companion_cube`, `reflection_cube`, `sphere_cube` | `Cube`           | `prop_weighted_cube`      | Weighted cube 类实体;会打印 `pickup_cube` / `drop_cube`。semantic_class 按模型细分:`metal_box.mdl`(含 companion)→ `weighted_cube`(`companion_cube` 仅为 alias 示例,不是独立 semantic class),`reflection_cube.mdl` → `reflection_cube`,`mp_ball.mdl` → `sphere_cube`。 |
| `monster_box`                                               | `MonsterBox`     | `prop_monster_box`        | Monster box;当前 high-level action 也按 `pickup_cube` / `drop_cube` 打印。 |
| `pedestal_button`, `pedestal`                               | `Pedestal`       | `prop_button`             | 台座按钮;按下时打印 `press_pedestal`。                                        |
| `floor_button`                                              | `Button`         | `prop_floor_button`       | 地板按钮。                                                               |
| `cube_button`                                               | `Button`         | `prop_floor_cube_button`  | 方块按钮。                                                               |
| `ball_button`                                               | `Button`         | `prop_floor_ball_button`  | 球按钮。                                                                |
| `entrance_door`, `exit_door`, `pre_entrance_door`           | `Door`           | `prop_testchamber_door`   | 测试室门;玩家穿过时打印 `go_through_door`。                                     |
| `fizzler`, `cleanser`                                       | `Fizzler`        | `trigger_portal_cleanser` | Fizzler / portal cleanser。                                          |
| `laser_catcher`                                             | `Laser`          | `prop_laser_catcher`      | Laser catcher。                                                      |
| `laser_relay`                                               | `Laser`          | `prop_laser_relay`        | Laser relay。                                                        |
| `turret`, `turret_37`                                       | `Turret`         | `npc_portal_turret_floor` | 地面炮塔。                                                               |
| `portal`                                                    | `Portal`         | `prop_portal`             | Portal 实体通常由 runtime 检测,不一定需要手写到 `entities`。                        |
| `cube_dropper`                                              | none / seen-only | `prop_dynamic`            | 常用于标注 dropper 模型;不是专门的 PBench device。                               |

`geometry` 不是 Source 实体,使用 PBench 自定义类型:

| spec 常用 alias 示例                           | geometry type | PBench 内部 classname | 说明                                                  |
| ------------------------------------------ | ------------- | ------------------- | --------------------------------------------------- |
| `high_wall`, `low_wall`, `wall_above_exit` | `plane`       | `pbench_plane`      | Portal surface / 平面区域;支持 `HasPortalOn` 等 predicate。 |
| `midair_platform`, `exit_platform`         | `volume`      | `pbench_volume`     | 空间区域;按 runtime tick 用 player bbox center 刷新;支持 `PlayerInside`。 |

Alias 命名建议保持语义稳定,不必等于 `targetname`。例如:

```yaml
entities:
  weighted_cube:
    targetname: cubedropper14383-cube_dropper_box
    classname: prop_weighted_cube
  pedestal_button:
    targetname: button77183-button
    classname: prop_button
  floor_button:
    targetname: button12249-button
    classname: prop_floor_button
```

## Seen Gate

`seen_gate` 用于避免玩家还没真正进入 chamber 时,门附近 trace/collision 状态提前暴露 chamber 内实体。当前支持用入口门的 `OnFullyOpen` 状态作为全局 gate:

```yaml
seen_gate:
  door: entrance_door
  predicate: IsFullyOpen
```

- `door`: `entities` 中声明的门别名,normalize 后会解析成真实 `targetname`。
- `predicate`: 当前只支持 `IsFullyOpen`。gate 第一次满足后会锁存(周期 tick 只负责维护该锁存这一世界状态),之后即使门重新关闭也不会挡住 observation 时的 seen 扫描。

## Active When(存在性门控)

`entities` / `geometry` 条目上的可选字段 `active_when` 描述"该实例处于激活状态"的条件。predicate 为 false 时,该实例**不进入 segmentation snapshot,也不参与 seen 扫描**;device 事件输出和 progress 求值不受影响。用于 fizzler / laser field 这类 deactivate 后引擎实体仍在、但视觉上已经消失的装置,以及依赖 conversion gel 才可用的 plane:

```yaml
entities:
  laser_field:
    targetname: barrierhazard_123
    classname: trigger_hurt
    active_when: "!(floor_button, IsPressed)"

  exit_barrier:
    targetname: barrierhazard_456
    classname: trigger_hurt
    active_when: "(progress, IsDone, solved)"

geometry:
  gel_wall:
    type: plane
    corner: [ ... ]
    active_when: "once (gel_signal, IsPressed)"
```

- 语法与 `progress` 的 predicate 表达式完全相同;表达式由周期 tick 逐 tick 采样(含 `once` / `for` / `handoff` 的时序状态),observation 时只读缓存。要锁存语义用 `once` 自行表达。
- 保留引用 `(progress, IsDone, <index/id>)` 直接引用 progress milestone 的完成状态:参数是 `progress` 条目的 `id`(省略 `id` 时为 `index`)。包含直接触发及后续 checkpoint 补齐的完成状态,per-life 锁存,死亡/reload 后随新 life 重置;gate 在 milestone 完成的同一 tick 生效(gating 采样在 progress 求值之后)。validator 会强校验引用的 index/id 存在,否则报 ERROR。`progress` 不能用作 entities/geometry 的别名。
- `active_when: false` 表示该实例永不进入 agent 观察;省略该字段(默认)表示始终可见。
- 门控按 `targetname` 匹配,包括 fizzler / laser field 这类只通过 classname 扫描进入分割的 volatile 实体;因此被门控的实体必须在 `entities` / `geometry` 中声明。
- **fail-open**:predicate 引用的 target / 谓词不可解析,或运行期求值异常时,实例保持可见——隐藏一个实际生效的 hazard 比多显示一个失效的 hazard 危害更大。此类失败会打印 warning。

## Geometry

```yaml
geometry:
  high_wall:
    type: plane
    corner: [384.581, 767.969, 511.186]
    u_corner: [383.712, 767.969, 384.312]
    v_corner: [257.383, 767.969, 511.337]

  midair_platform:
    type: volume
    corner: [382.766, 766.337, 384.031]
    u_corner: [383.504, 640.411, 384.031]
    v_corner: [257.65, 766.493, 384.031]
    w_corner: [383.63, 767.969, 510.9]
```

- `plane` 需要 `corner/u_corner/v_corner`。
- `volume` 需要 `corner/u_corner/v_corner/w_corner`。
- 可选字段:`thickness`、`debug`。
- `volume` 不会创建 Source `trigger_multiple`,只作为 PBench 几何区域存在。VScript 每个 runtime tick 根据 player bbox center 刷新 `PlayerInside` 状态。
- `plane` 可以只保留几何定义,用于恢复或替代路线,而不加入 `seen` / `triggers`。这两个列表显式决定覆盖率的统计范围；交互标注默认添加的条目可以按任务需要移除。`volume` 仍不得加入这两个列表。

## Progress

`progress` 表示“首次达成某个关键状态”。即使之后状态回退,已经打印的 progress event 仍然保留。Progress 偏状态,high-level action 偏过程。

规范:

- `index` 从 `1` 开始,按 YAML 列表顺序严格递增。
- 第一个 progress 通常是进入 chamber,最后一个通常是进入 exit door。
- 每个 progress 的 `predicate` 是该 milestone 的权威完成条件。
- VScript 每 tick 按注册顺序检查所有 progress,前面的节点未完成不会阻止后面的节点求值。命中节点 `i` 时,所有尚未完成的 `1..i` 节点在当前时刻补齐,各自输出 progress event,使用当前 effort 快照;已完成节点的首次时间保持不变。
- 需要阶段依赖时,在节点 `i` 的 predicate 中显式写 `(progress, IsDone, j) & 原条件`,其中 `j` 必须是之前的节点。参数使用节点的 `id`(未设置时使用 `index`);validator 拒绝未知、自身和向后引用。`active_when` 仍可引用任意已声明节点。
- `IsDone` 包含直接触发和被后续 checkpoint 补齐的状态。同 tick 已完成的前置节点可供后续 predicate 读取;不重复求值同一节点的时间算子。若需要证明某个操作确实发生,使用对应实体的历史谓词,如 `(pedestal_button, HasBeenPressed)`。
- 每条 life 内,同一个 progress 只打印一次;死亡/reload 后 VScript 清空 latch,新 life 从 progress 1 重新监控。
- Python score 使用 run 级别最高 checkpoint rank:看到 `{1, 3}` 计为完成到 `3`,在节点 3 的事件时刻补齐此前进度;死亡不降低最佳进度,重复节点不累加。评分 metadata 的 `semantics` 为 `puzzle_checkpoint_prefix_v2`。

例如,较弱的 portal 配置可以绑定前置阶段,实际到达出口平台则可以独立认可其他解法:

```yaml
- index: 3
  predicate: (progress, IsDone, 2) & (plane_momentum, HasPortalOn) & (plane_angled, HasPortalOn)
- index: 4
  predicate: (exit_platform, PlayerInside)
```

节点 4 可直接补齐 1..4,即使节点 3 的前置条件从未成立。补齐表示获得阶段进度,不表示每个被跳过的实体条件曾经成立。

推荐粒度:

- 已经首次到达关键区域。
- 已经解锁/完成某个子任务。
- 已经建立关键 portal 路径。
- 已经让 cube/button/laser/door 等状态向最终完成推进一步。
- 该事实有评测意义,而不只是瞬时移动或低层操作。

示例:

```yaml
progress:
  - index: 1
    predicate: "(entrance_door, HasPlayerPassed)"
    instruction: "Enter the test chamber."
    reference_steps:
      - predicate: "(entrance_door, HasPlayerPassed)"

  - index: 2
    predicate: "(midair_platform, PlayerInside)"
    instruction: "Shoot portals and reach {midair_platform}."
    reference_steps:
      - predicate: "(high_wall, HasPortalOn)"
      - predicate: "(low_wall, HasPortalOn)"
      - predicate: "(midair_platform, PlayerInside)"
```

`instruction/reference_steps/assumes` 只保存在 Python 侧作为 metadata;VScript 只接收 `index/id/predicates`。

### Reference Steps

`reference_steps` 描述从上一个 progress 到当前 progress 的参考状态检查,可以复用之前 transition 留下的世界状态,不要求从空状态重做。

- `predicate`: 该参考步骤的完成条件;Python 会解析保存,但当前 score 不使用。
- `assumes`: 当前 progress transition 依赖的既有状态,例如上一步留下的 portal。

## Predicate 表达式

推荐字符串格式:

```text
(target, PredicateName, arg1, arg2) & !(other, Predicate)
```

支持:

- `&`: and
- `|`: or
- `!`: not
- `once predicate`: predicate 在当前 life 的某个更早 tick 曾经成立
- `((predicate) for x)`: predicate 连续成立至少 `x` 秒
- `((predicate) recent x)`: predicate 最近一次由假变真(含当前 tick)发生在 `x` 秒内
- `(predicate1 handoff predicate2, x)`: predicate1 完成并结束后,predicate2 必须在 `x` 秒内开始
- 括号分组

用法示例:

```yaml
progress:
  - index: 0
    predicate: "((cube, IsOnButton, floor_button) for 3)"
  - index: 1
    predicate: "(((plane1, HasPortalOn) & (plane2, HasPortalOn)) for 3) handoff ((plane1, HasPortalOn) & (plane3, HasPortalOn)), 0.5"
  - index: 2
    predicate: "(exit_door, IsFullyOpen) & once (pedestal, IsPressed)"
```

- `once A` 是严格过去语义:A 第一次变成 true 的当前 tick,`once A` 仍为 false;从下一个 tick 起为 true,并保持到当前 life 结束。
- `once` 的历史状态会在玩家重生或地图重置时清空。
- `for x` 表示前面的 predicate 需要连续为真至少 `x` 秒。
- `(A recent x)` 表示 A 的最近一次由假变真(含当前 tick)距现在不超过 `x` 秒;A 之后是否保持为真不影响结果。适合"按下按钮后装置暂时消失"的时序,例如 pedestal button 按下后 fizzler 消失 3 秒再恢复,写 `active_when: "!((ped_button, IsPressed) recent 3)"`。电平式"最近 x 秒内 A 是否为真"不需要单独的算子表达——对锁存型按钮 `recent` 才是正确语义(IsPressed 永不回假时电平窗口会永远为真)。
- `A handoff B, x` 表示 A 先发生;A 满足可选持续时间并结束后,B 必须在 `x` 秒内开始。
- B 持续期间 A 必须保持 false;B 中断或 A 恢复都会重置本次 handoff。
- `handoff` 必须是整个 predicate 的最外层。两侧允许 `&` / `|` / `!`,并各自最多包一层最外层 `for`。
- 不支持嵌套 `handoff`、在 handoff 外再套 `for`,或在 handoff 两侧的布尔表达式内部嵌套 `for`。
- 最外层不强制再包一层 `()`,但每个原子 predicate 或子表达式仍然需要用 `()` 分组。

`for x` 的精确定义是:当前 tick 该 predicate 为真,并且它已经连续为真至少 `x` 秒。也就是从它连续变成 true 的那一刻开始计时,直到当前 tick 已累计达到 `x` 秒。

Python 会解析为 VScript canonical expression,例如:

```text
(plane2, HasPortalOn) & (plane1, HasPortalOn)
```

会变成:

```text
["and", ["plane2", "HasPortalOn"], ["plane1", "HasPortalOn"]]
```

时序 predicate 会解析成 canonical expression:

```text
(exit_door, IsFullyOpen) & once (pedestal, IsPressed)
```

会变成:

```text
["and",
  ["exit_door", "IsFullyOpen"],
  ["once", ["pedestal", "IsPressed"]]]
```

```text
((cube, IsOnButton, button) for 3)
```

会变成:

```text
["for", 3.0, ["cube", "IsOnButton", "button"]]
```

```text
(((plane1, HasPortalOn) & (plane2, HasPortalOn)) for 3)
handoff
((plane1, HasPortalOn) & (plane3, HasPortalOn)), 0.5
```

会变成:

```text
["handoff", 0.5,
  ["for", 3.0, ["and", ["plane1", "HasPortalOn"], ["plane2", "HasPortalOn"]]],
  ["and", ["plane1", "HasPortalOn"], ["plane3", "HasPortalOn"]]]
```

## 可用 Predicate

- `Cube`: `IsHeld`, `IsOnButton`, `IsPainted`, `IsPowered`, `IsDestroyed`
- `Button`: `IsPressed`, `IsAnyPressed`, `IsFloorButton`, `IsCubeButton`, `IsBallButton`
- `Pedestal`: `IsPressed`, `HasBeenPressed`, `IsAnyPressed`
- `Plane`: `HasPortalOn`, `PlayerOn`, `EntityOn`
- `Volume`: `PlayerInside`, `EntityInside`

`EntityInside` 使用 `(volume, EntityInside, entity)`,按目标实体包围盒中心是否位于
volume 内判断,例如:

```yaml
predicate: (cube_region, EntityInside, weighted_cube)
```
- `Door`: `IsOpening`, `IsClosing`, `IsFullyOpen`, `IsFullyClosed`, `HasPlayerPassed`
- `Laser`: `IsPowered`, `IsAnyPowered`, `IsCatcher`, `IsRelay`
- `Fizzler`: `HasDissolved`, `HasFizzled`
- `Turret`: `IsHeld`, `IsPainted`, `IsDeployed`, `IsTipped`, `IsDamaged`, `IsDestroyed`, `IsMissing`
- `Portal`: `HasPlaced`, `HasTeleported`, `IsActive`, `HasPortalInRegion`, `OnPlane`
- `Progress`(保留 target `progress`,不是 map entity): `IsDone`。`(progress, IsDone, id)` 表示该 progress milestone 已完成;参数是 progress 条目的 `id`,省略时为 `index`。per-life 语义,死亡/reload 后重置。

`Pedestal.HasBeenPressed` 在对应 pedestal 第一次触发 `OnPressed` 后锁存为真,
`OnButtonReset` 不会清除它;它会在新的 benchmark life/spec reset 时随 device entity
state 一起重置。需要检测按钮当前是否仍处于 pressed 状态时,继续使用 `IsPressed`。

## 可用 Trigger Outputs

- `Button/Pedestal`: `OnPressed`, `OnUnPressed`, `OnButtonReset`
- `Door`: `OnOpen`, `OnClose`, `OnFullyOpen`, `OnFullyClosed`, `OnPlayerPass`
- `Cube/MonsterBox`: `OnPlayerPickup`, `OnPhysGunDrop`, `OnFizzled`, `OnOutOfWorld`, `OnPainted`, `OnPowered`, `OnUnpowered`
- `Laser`: `OnPowered`, `OnUnpowered`
- `Fizzler`: `OnDissolve`, `OnFizzleAllPortals`, `OnStartTouch`, `OnEndTouch`
- `FaithPlate`: `OnCatapulted`
- `Turret`: `OnPhysGunDrop`, `OnPainted`, `OnDamaged`, `OnDeploy`, `OnRetire`, `OnTipped`, `OnDeath`
- `Plane/PortalDetector`: `OnStartTouchPortal`, `OnEndTouchPortal`

Fizzler 的原生引擎 output `OnFizzle` 在运行时转换为 `OnFizzleAllPortals`；
地图 `triggers[].output` 使用后者,与运行时事件及 trigger 匹配器保持一致。
旧名称 `OnFizzle` 不属于地图 trigger 协议。

## Runtime registration and evaluation

Python loads and normalizes the map once per session, registers it through
`BenchmarkLifecycle`, and reuses the frozen map after death. Required maps must
exist; manual free-play lifecycle use can initialize minimal session metadata.
Bootstrap, registration ordering and readiness are defined in
[VScript runtime](vscript_runtime.md#加载方式).

Session schema and map checksums are defined in [session recording](session_recording.md).
Single-run evaluation and batch reports are described in
[experiment management](../usage.md).

## Optional offline analysis metadata

`analysis` 按地图记录作者解法使用的物理规则、执行约束与局部依赖组合。标注保留到规范化地图与 session 快照中,但不进入 VScript、模型输入、Layout 或评分。

这些字段只用于离线分类；它们不是运行时模型输入或额外评分条件。

```yaml
analysis:
  annotation_status: unreviewed
  mechanisms:
    - property_transport
    - surface_state
    - momentum_transport
  constraints:
    - resource_reconfiguration
  dependency_chains:
    - chain: [property_transport, surface_state, momentum_transport]
      evidence: >-
        plan 描述通过 portal 输送加速 gel,形成跑道；随后重新配置
        portal,沿跑道加速并飞到出口平台。铺设表面提供后续飞行所需的速度。
```

以上为格式示例,不是某张地图全部标签已审核完成的记录。

合法规则族与执行约束的标签、含义和判定边界统一见 标注规范。这里不按设备出现自动推断标签；loader 使用代码中的固定词表校验。

字段和校验约定：

- `annotation_status` 为 `unreviewed` 或 `reviewed`。模型初稿使用前者；后者要求实际作者/人工文本审核,不表示已经完成游戏验证。
- 完成的标注显式包含 `mechanisms`、`constraints` 和 `dependency_chains`；其中 `mechanisms` 非空,两个标签列表无重复。确认无相关约束或跨规则组合时,对应列表用 `[]`。缺失或未确认不能直接解释为零标签。
- 未完成的 `unreviewed` 草稿可省略未知字段,loader 保留缺失,不自动补 `[]`；显式空 `mechanisms` 非法。`reviewed` 必须具备三个列表。离线统计排除不完整项,正式分层/关联分组另须满足真实人工审核。
- 每条依赖链只含 `chain` 与 `evidence`。`chain` 按物理依赖方向排列,至少包含两个不同规则族,所有标签均须存在于地图级 `mechanisms`。
- `evidence` 从实际 plan 提取或忠实概括,说明前一种规则产生什么条件、后一种如何利用。使用 `{alias}` 时应引用当前地图声明的对象。不要逐步 `effect`,不要总 `rationale`。
- 不要求逐 progress 标注,不手填整图 `interaction_type`。整图是否包含组合由有效链是否存在派生；链外可同时存在独立使用。
- A → B → C 不再重复登记子链；共同前提或分支在证据中明确,不强行排序并行步骤,不穷举全部路径,不由链数量或长度计算难度。
- 新格式拒绝未知字段、非法标签、错误类型、相邻重复规则和无效链引用；validator 复用 loader 的权威校验。链中不同阶段可非相邻重复同一规则族,证据中的 `{alias}` 必须已声明。

`static_graph` 继续是可选的自然语言对象因果关系文本,例如 `{button} opens {exit_door}`,引用的 alias 必须已声明。它描述对象控制关系,不替代 `dependency_chains`,也不属于本次逐图标注的必填项；不自动加入 Layout。标注工具应保留未编辑的其他顶层元数据。

现有地图的 progress 均由作者保证为通关必要条件且严格按序成立,但节点不是物理机制的自然分段,也不能单凭它们证明作者解法中的每种机制对所有有效解法都必要。Alias、类型和文本校验不能证明游戏中的物理事实,实际可执行性仍需游戏见证。

入口的原子通过条件 `(entrance_door, HasPlayerPassed)` 保留监测 index，但不参与 puzzle progress；其余 index 映射为连续计分 rank，例子中的 rank 均指此映射后的顺序。
