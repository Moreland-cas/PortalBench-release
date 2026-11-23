# 评分与分析指标

评分实现:pbench/eval/metrics/progress.py、pbench/eval/aggregates/progress.py。
聚合版本:**milestone_weighted_v1**;进度语义:**puzzle_checkpoint_prefix_v2**。已有单次运行事件可离线复算,但旧运行没有监测到的后续 checkpoint 无法从 progress 日志恢复,不能用离线复算代替新运行对照。旧results.json不能直接被当作新结果。

## 1. 每运行的最长前缀

地图i共有K_i个按完成程度排列的谜题milestone。入口通过 `(entrance_door, HasPlayerPassed)` 只作 admission 记录，不进入分子、分母或曲线；出口继续计分。原始监测事件和 index 不改，离线将其余节点重映射为连续 rank。一次独立运行可以包含多个life。
p_i,l(t) 为life l截至累计游戏时间t到达的最高checkpoint rank;到达rank k即在该事件时刻获得1..k的进度。主记录:
P_i(t) = max_l p_i,l(t),P_i = max_l p_i,l。

死亡不降低best-so-far progress;不累加重复milestone、不把life当作独立试验。运行时会为被补齐的节点逐个输出当前时间和effort快照,既有节点保留首次完成时间。
穿过配置的出口门等价于到达最终 checkpoint,在出口时刻补齐全图进度并计满分。
跳关时记录 `progress_checkpoint_skipped` warning；游戏端用 `skipped_progress_ids` 保留补齐来源,离线评估将 warning 保存到 `run.diagnostics.completion_warnings`。warning 不影响计分或后续实例。
节点默认可独立触发;确有前置依赖时由predicate显式引用更早节点的 `(progress, IsDone, id)`。IsDone包含被补齐的状态。线性顺序表示完成程度,不要求所有解法都实际经历每个谓词。每个milestone是评分状态flag,不保证对应一个独立规划子目标。

| 每运行字段 | 含义 |
| --- | --- |
| progress/metrics/max_prefix | P_i,跨life最佳前缀长度 |
| progress/metadata/total | K_i,spec中的不同rank数 |
| progress/metrics/max_normalized | P_i/K_i,逐图展示/敏感性/诊断用 |
| progress/series/time_curve | 累计游戏时间、prefix、normalized,单调best-so-far |
| task/metrics/success | 最终完成事件是否在运行预算内出现 |

原始index先映射为连续rank;不假设YAML index的最大数字就是分母。

通关判定包含截止时刻,超时完成不计成功,失败的 `tts_capped` 取计划时间上限。
新 session 的 `run.count_agent_time` 保存预算口径；为 true 时,完成事件的累计游戏时间加
`agent_time_before_event` 必须不超过上限。缺少该设置的旧 session 按累计游戏时间判定。
TTS 仍报告累计游戏时间；超时事件保留在原始记录中用于诊断。

运行时的地图终止采用三个独立条件：时间上限、最终 progress、出口门通过事件。
地图声明的 `exit_door` 触发 `OnPlayerPass`(兼容 `OnPlayerPassed`)即停止当前图,
中断当前动作并跳过动作列表余项；`run_end.completion_reason` 记录 `progress` 或 `exit_door`。
预算内的首次通关信号决定完成时间,截止时刻包含在预算内。

离线评估先检查出口事件所在 life 的最高checkpoint rank。若穿过出口门但尚未记录最终checkpoint,
记录 `exit_door_progress_mismatch` warning,列出地图、run、life、
出口事件时间、实际前缀和缺失节点,并保存到 `run.diagnostics.completion_warnings`。
继续返回评分及执行批量评估,不阻断后续游戏实例；出口事件在该时刻获得最终 rank 和完整前缀,progress 计满分。检查不跨 life 拼接节点,
新运行以 `run.termination_protocol: 1` 标记：出口回调内对同一终止状态正常检查一次 progress,
随后输出 `task_terminal`,冻结游戏计时与 effort。Python 最多等待 2 秒墙钟时间确认快照及此前事件
已收齐,不额外推进游戏。终止快照之后的事件只作诊断,不能修复前缀或加入评分；
旧协议仍按同 life 全部记录检查。缺失/损坏快照及收尾确认失败单独报
`TerminalSettlementError`(`terminal_settlement_failed`),不能当作地图标注错误。
离线评估不改写原始事件,已记录后续checkpoint时按其rank认可前缀;只有出口事件而无最终checkpoint时记录上述 warning 并按出口到达时刻计满分。effort 和 penalty 使用同一到达时刻补齐,缺失的 effort 数据仍保持未知；不排除出通关率分母。

## 2. 三项主要结果

### Milestone-weighted final progress

~~~text
Progress = sum_i P_i / sum_i K_i
~~~

每个i是独立map-run,不是life。每图同等重复数;独立重复不可取best-of-three。
例如3节点地图完成1个,7节点地图完成1个：主评分2/10=20%。

权重假设:标注者认为相邻milestone的控制复杂度大致相近,因此将milestone作为进度单位。该指标不保证等认知难度,不是无假设评分;节点较多的图贡献更大权重。
真实字段:summary.progress.final_progress、completed_milestones、total_milestones、n、excluded_runs、aggregation。

### Map completion rate

~~~text
Completion = completed map-runs / all scored map-runs
~~~

独立于milestone数,字段summary.task.success_rate。人类和VLM采用相同定义;比较同样地图/预算。不得将completion与progress相除为“人类比例”。

### Pooled progress-over-time curve

~~~text
Progress(t) = sum_i P_i(t) / sum_i K_i
~~~

全部时点用相同图集、相同分母;零进度运行仍进分母。提前完成或模型因决策/调用上限停止的运行延续最后值到共同预算。基础设施故障不伪装成正常plateau。
横轴是跨life累计游戏时间,不是wall time;默认count_agent_time false,推理时暂停。只画共同计划预算范围,不将工具生成的预算外延长曲线解释为额外测试。
评估器自动以运行配置的 `time_limit_seconds` 为上限,默认 300 秒；600/1200 秒运行使用各自上限。提前通关或调用耗尽不缩短计划横轴。不同预算只比较共同范围,通用聚合取最小计划上限,超过上限的显式 checkpoints 也会裁掉,不再默认输出到 1800 秒。
字段:summary.progress.curve.times/mean;mean是pooled值,不是逐图normalized均值。progress@Ts使用相同公式。

缺失时间的progress事件会贡献final分数但无法定位曲线时间;检查untimed_progress_event_count。正式报告先修复或说明记录,不伪造时间;正常完整日志在共同预算结束时曲线应等于final progress。

不计算或输出 macro final progress。逐图 P_i/K_i 仅保留用于个案展示、分组和重复离散程度,不构成另一项总体排名。

推进速度通过共同计划预算内的进度曲线和 progress@Ts 展示,不额外合成为时间标量。

## 3. 分析指标

| 指标组 | 用途 | 边界 |
| --- | --- | --- |
| seen / key-entity visibility | Main的观测覆盖 | 看到不等于理解;oracle layout知道对象不等于seen |
| trigger | 是否发生关键交互、案例定位 | 不自动等于正确策略 |
| penalty / deaths | 危险与重试行为 | 不从progress扣分 |
| effort / path / view movement | 控制负担与效率线索 | 不与主progress合成任意总分 |
| action/decision/model calls | 设置开销与动作复杂度 | Layout+Plan 下 egocentric vs grounded 动作数不可当同一工作单位;结合调用预算终止原因解释 |
| model cost、tokens、latency | effort及模型比较成本 | 和游戏时间分开 |
| protocol friction / run ending | 格式/接口/失败影响 | completed动作不代表任务成功 |
| notebook size/churn | 固定记忆协议是否被使用 | 不成为额外主claim |

不加每milestone通过率、独立planning分数、revision/stuck-loop分数或plan–act gap。
现有分析指标保留记录,按实际发现选择图表;不要求把每项都写成实验。

seen/trigger 覆盖率按 `pooled_coverage_v1` 合并：`sum(每运行不同命中数) / sum(每运行标注集合大小)`,不平均逐图百分比。seen 的集合为冻结 spec 的不同 targetname；trigger 的集合为不同 `(targetname, output)`。同一运行跨 life 去重,不同独立 trial 各自贡献分子和分母。`summary.information` 保留两项 rate、命中数、分母和 `coverage.seen/trigger` 的有效、空集合、缺失及无效运行数；分母为空时 rate 为 null,真实零命中且分母非空的运行仍进入聚合。suite 逐运行行同时导出这些分子、分母和比例,便于子集重算。

这些指标用于观测覆盖、关键交互覆盖与失败案例的辅助分析。最终覆盖率不能表示探索速度；随时间的探索分析需要另外从带时间的去重首次命中事件构造累计覆盖曲线,并保持固定分母。

- 优先在相同 Main 协议内、相同地图和预算下比较不同算法的探索行为。Layout 条件提前提供全局对象位置,但只有实际看到的对象才计入 seen；layout 中已知对象不计作已见。跨条件的 layout/plan 差异反映额外信息帮助后的行为变化,不能解释成独立探索能力差值。
- 覆盖越高不一定越好：算法可能快速找到必要对象并成功,也可能遍历所有对象仍未解出。高覆盖不保证正确理解或策略,低覆盖也可能来自提前成功。因此应同时展示 progress、通关结果和覆盖指标,不单独按覆盖率或覆盖速度给算法排名,避免奖励无效探索。

### 进度与累计token曲线

使用上下两个共享累计游戏时间轴的面板,分别展示进度与累计token消耗；同一模型使用相同颜色。两条曲线均单调不减,不计算progress/token比值,不输出旧的 `progress_per_mtok_input`。

~~~text
ProgressSum(t) = sum_i P_i(t)
Progress(t) = ProgressSum(t) / sum_i K_i
InputTokens(t) = sum_i sum_{j: t_i,j <= t} prompt_tokens_i,j
OutputTokens(t) = sum_i sum_{j: t_i,j <= t} completion_tokens_i,j
Tokens(t) = InputTokens(t) + OutputTokens(t)
~~~

i是独立map-run,j是一次完整模型返回；t_i,j是该返回对应决策帧的累计游戏时间。正文优先使用与主评分一致的pooled Progress(t)；同一图集、相同重复数时也可展示ProgressSum(t)。token曲线直接加总原始消耗,不按milestone数加权,也不平均逐运行的效率比值。两个面板必须使用同一批map-runs；缺失日志不能只从token面板静默排除。

- 可分别画累计input/output,也可画两者之和；reasoning tokens通常已包含在completion中,cached tokens是prompt的子集,不重复相加。重复发送的上下文按每次请求实际报告的输入消耗计入,不按唯一文本去重。
- 默认推理时暂停游戏,所以完整返回在对应决策帧的游戏时间上形成阶梯；多个返回可位于同一时间点。不用wall time替代,不把单次usage摊平成生成过程中的逐token测量,也不对阶梯做线性插值。
- 空内容、非法JSON和非法动作的完整返回同样消耗tokens,按 `model_response.usage` 计入；不要再从对应 `model_error` 重复计数。传输失败、不完整流或未报告usage的请求可能已有消耗,必须报告缺失或未知,不能当作零消耗或声称精确账单。
- 提前通关、decision/call上限停止后延续实际累计值到共同计划预算；基础设施故障单列,预算外不延长为额外测试。不同模型tokens单价不同,跨模型经济成本需要另外报告实际费用。

现有 `decisions.jsonl` 可用于离线重建：以 `model_response.frame_ref` 的 `(life_id, env_step)` 关联 `observation.frame_ref`,读取后者的 `game_time_seconds`,逐次累加响应的 `usage.prompt_tokens` / `usage.completion_tokens`。同一时间点合并增量；缺失usage或找不到对应帧时标记记录缺口,不猜测时间。`recorded_at`是wall时间,不能直接充当游戏时间。跨life使用观测中已累计的游戏时间,不再重复加life偏移。

`evaluate` 将可加的稀疏增量保存到 `summary.usage.token_timeline`,不先生成逐图曲线：

- `events`：按时间合并的 `{t, reported_input_tokens, reported_output_tokens, unknown_input_attempts, unknown_output_attempts, failed_attempts}`,不要求存储顺序；token字段是该时间点的已报告增量,unknown字段是消耗未知的请求次数,不把缺失量补成零。多个独立运行的增量与计数可以直接相加。
- `n/n_with_logs`：与progress完全相同的可评分map-run集合大小及其中有匹配日志的数量；缺失或地图身份不匹配的日志仍占据该集合的一个位置。`budget_seconds`是这批运行共同计划预算的最小值,缺少预算记录时为null。
- `coverage`：缺失日志、缺少run_end、日志损坏或响应记录缺口、缺失input/output usage、失败请求、无法定位时间的响应等计数；`untimed`单独保留无法定位的已报告增量和未知请求数。`complete`标记整个稀疏记录是否完整。

绘图时调用 `pbench.eval.aggregates.tokens.cumulative_token_curve(timeline)`,只对最终合并后的事件按时间排序、做一次前缀累加,得到 `times/input_tokens/output_tokens/total_tokens` 数组。同一时点的增量一次计入；保留真实的小数时间,不先按固定时间桶取整。曲线截到 `budget_seconds`,若预算未知则止于最后一个可定位事件。可用 `step(times, total_tokens, where="post")` 绘图,并将progress面板限制到相同预算；不需要逐图绘图或插值后再平均。

缺少某类usage或发生失败请求后,该类精确累计值从对应时点起为null；total在input/output任一未知时也是null。缺失日志、未正常结束/基础设施错误、日志损坏或响应记录缺口使整条曲线不可确认为完整,返回null；无法定位时间的响应也不猜测放入某个时间点。已知增量仍保存在稀疏记录中,供审计使用。绘图函数的 `complete` 描述实际输出时间范围内是否均有精确值。

`summary.usage` 的每运行input/output总量不再将未报告usage当成零；不完整运行在对应分布中不计入有效count,`input_tokens_total/output_tokens_total`在任一已加载运行消耗未知时为null。`reported_input_tokens/reported_output_tokens`另外保留已报告部分的合计,只能当作已知消耗,不能冒充完整总量；这些总量统计的 `n` 是实际加载日志数,时间线的图集完整性以 `token_timeline.coverage` 为准。

只剩旧 `results.json` 的token总量、或旧日志没有逐次 `model_response` 时,无法恢复时间增量。历史结果保留原样；有原始日志时重新evaluate会输出token时间线且不再输出旧比值,不必新增日志字段。

### 预算使用与终止

当前 track 的任务预算是游戏时间和 action-list 交互次数；模型调用是单独诊断,
只有显式设置 `max_model_calls` 的历史或自定义配置才有调用上限。

`summary.budget` 和 `runs[].budget` 分开记录：

- `game_time_utilization = game_time_seconds / time_limit_seconds`。
- `interaction_utilization = interaction_count / max_interactions`。
- `model_call_utilization = completed_model_calls / max_model_calls`。
- `decision_utilization = decisions / max_decisions`,未设置该上限时为 null。
- `stop_reason_counts` 保留原始原因,`termination_counts/rates` 区分 completed、time_limit、interaction_limit、model_call_limit、decision_limit、model_error、infrastructure_error 等。agent_error 归入 model_error；传输重试耗尽的 decision 与完整返回的格式错误分别统计。

不将利用率截断为 1,以便发现预算越界。缺少终止记录时不根据部分日志伪造最终调用/decision 利用率；每项分布的 count 只统计有可用值的运行。E10 同时提高游戏时间与交互次数,不能解释成单一时间效应；调用量和费用另行报告。

### 游戏时间、VLM时间与调度时间

- `run_end.game_time_seconds` 是跨life累计的游戏实际运行时间；TTS使用该游戏时间,
  不以整个实验的墙钟耗时代替。预算是否另计agent时间由 `count_agent_time` 决定。
- `model_response.api_seconds` 是一次完成响应的客户端耗时,包含网络、代理、排队与生成延迟。
  对这些响应求和得到 `model_response_seconds`(完成响应耗时),排除失败请求及退避等待；
  成功的重试响应本身仍计入。完整返回但JSON/动作格式无效、空输出也计入,不能只挑可用动作。
  `summary.usage.decision_latency_seconds` 的p50/p95同样来自这些响应；它不是provider内部的纯推理时间。
- `model_request_recovery_seconds`(全部请求及恢复耗时)计量整个agent推理调用区间,
  包含完整响应、失败请求、内部重试、退避等待及少量请求构造/解析开销,不包含游戏动作执行。
  该值与既有 `model_inference_seconds` 口径相同；不是纯API请求时长。
  两种时间是包含关系,不能相加,也不能将差值全部解释为网络重试(其中还有本地开销)。
- 新run的 `run_end` 与运行快照均记录上述两个字段,评估JSON的 `runs[]` 同名输出,
  并保留 `game_time_seconds`。`summary.usage` 分别输出 `model_response_seconds_total`、
  `model_request_recovery_seconds_total` 和对应的 `*_per_run` 分布。
  单图及suite HTML总览分别显示 Completed-response time 与 Requests + recovery incl. retries。
  suite总量为选入评估的各run时间之和,不能当作并行调度的实际经过时间；也不包含被替代的故障地图attempt。
- `summary.usage.model_time_coverage` 保留响应调用数、已计时响应数、两种时间各自可用的run数。
  完整响应耗时要求trace完整且每次响应均有有限非负耗时；缺失不是零。
  没有完整run_end、缺少历史整次调用计时或计划run缺失时,相应总量为null,分布只覆盖可用run。
  旧日志可由逐次响应和 `run_end.model_inference_seconds` 离线恢复两种口径；缺项不根据API耗时推测退避等待。
- `run_end.model_api_seconds`(评估中的 `api_s` / `summary.usage.api_seconds_per_run`)
  合计响应与失败请求的API耗时,包含失败尝试,不包含退避sleep。
  旧字段的含义保持不变,不能直接当作“不含失败重试的VLM时间”。
- `timing.json` 的当前轮次、累计执行与首次启动后经过时间仅用于调度查看,
  详见[调度耗时](../usage.md)。它们不改变上述指标或评分。

### 实际费用及覆盖率

Batch评估新增 `summary.costs`,状态JSON对应 `cost_breakdown`,区分两类主要费用：

- `benchmark`：最终选入计分的有效attempt费用,包含通关和正常预算耗尽的失败；同一attempt内部的请求重试也计入此类。用于benchmark成本比较。
- `retry_overhead`：未计分且已结束或被后续attempt替代的运行费用,用于查看故障和重复运行带来的额外支出。
- `pending`：尚未有效完成或被替代的最新未结束attempt,暂不算重跑损耗。
- `actual_spend`：上述互斥类别之和,用于实际支出对账。仅涵盖当前batch已存在的attempt,不估算未来未执行地图或服务器/GPU费用。

每类保留 `reported_cost_usd`(已报告小计)、`cost_usd_total`(有未知费用时为null),以及费用缺失调用、用量未知失败请求、不完整轨迹和缺日志计数。HTML总览展示正式评测费用、重跑额外费用、实际支出已报告小计与未知请求数；运行中另显示待归类费用。原有 `attempt_usage.selected/nonselected` 明细保留。

以 provider 返回的 `model_response.usage.cost`(美元)为准,`summary.usage.cost_usd_total/cost_usd_per_run` 和 `runs[].cost_usd` 分别给出总费用、每运行分布与单次费用。`cost_usage.reported_calls/completed_calls/reported_fraction` 表示完整返回中有费用记录的覆盖率；输入/输出 token 覆盖率对应 `input_usage/output_usage`。

只有全部调用有费用、模型 trace 完整且没有费用未知的失败请求,才确认该运行总额。缺失为 null,真实零费用保留 0。`reported_cost_usd` 是已报告部分,不冒充完整账单；suite 缺少计划运行或匹配日志时整体总额也为 null。`cost_details` 的子项可能与 cost 重叠,不再次相加；失败/中断请求可能已计费,需要服务端账单核对,不能由价目表猜成真实费用。

### 数据完整性

`summary.integrity` 输出 planned/collected/scored map-runs、unique maps、缺少 events 或匹配 decisions 的数量、缺少 run_start/run_end、基础设施及持久化错误、损坏日志行、未定时/未知 ID 的 progress,以及曲线计划终点与 final 不一致的 run ID。scored 表示现有事件可计算分子分母,不代表基础设施错误已获准进入正式主表。`complete` 是完整记录审计结果,usage/费用是否充分另看各自覆盖率。

Suite 的计划数量取自 `experiment.json.maps`,不能只对磁盘上存在的有效文件计数。缺少计划数据或出现基础设施/持久化错误时,保留已记录的 final 诊断分数并公开缺口,时间曲线和 checkpoints 不伪装成正常 plateau；应补跑后再用于正式报告。正常运行若有未定时 progress 或终点不一致,曲线同样返回 null,避免用不完整曲线作主结果。

### 按完整模型返回次数的进度

`summary.call_progress` 使用同一可评分 map-run 集合与 milestone 分母：`Progress(c) = sum_i P_i(c) / sum_i K_i`。c 是完整模型返回次数,空内容、非法 JSON、非法动作均计数,传输失败和不完整流不计数。它是调用成本诊断,不替代主游戏时间曲线。

Python 为私有 progress 事件附加 `completed_model_calls`,单次评分输出 `progress.series.call_curve`；不由 wall time 推测归属,也不向模型公开 milestone。默认输出 50/100/200/300 calls checkpoints(不超过计划上限),曲线保留真实进度变化点,`budget_calls` 是共同计划调用上限。提前通关后延续最后值；未设置上限、缺少归属或完整 trace 时明确标为不可确认,保留分母,不只挑记录充分的子集作图。

### 跨 life 的运动量

新运动量版本为 `velocity_trapezoid_v2`。每 life 在 runtime tick 及事件/结束快照时,用引擎速度模长作梯形积分：`path += (speed_previous + speed_current) / 2 * dt`,单位为 Source units。周期采样上限为 30 Hz,实际频率受地图 `tick_interval` 限制(默认 0.1 秒,即约 10 Hz),不能将 `sample_hz` 当作实测频率。portal 两端的坐标跳变不计入物理路程,不用距离阈值删除高速运动；原位置差累加单独保存为 `position_delta_integral`,只作诊断。该量是采样近似,不是最短路径或 SPL。

死亡事件保留该 life 的 effort,Python 在运行结束前读取暂停状态的最终快照,将各 life 的 `effort_end` 随 events.json 保存。`effort.metrics.path_total/view_total` 累加所有 life 的结束值,包含死亡前尝试和最后 milestone 之后的尾部；`summary.effort.totals` 给出总量、分布和缺失数量。缺少结束快照、旧版本快照或采样缺口时全程值为 null,已知部分另作 reported 值,不能用最后一次 milestone 值替代结束值。

`path_to_progress/view_to_progress` 保留当前 life 内首次到达的局部诊断值；新增 `run_path_to_progress/run_view_to_progress` 包含之前 life 的结束量。view 是实际相机 yaw/pitch 总变化,包含 portal 导致的视角变化,不解释为纯粹的主动鼠标操作或独立控制能力。

## 4. 统计与缺失

- 相同集合的setting差值;plan子集用同子集的Main/Layout重算分母。

- 一个聚合组只包含相同模型、setting、reasoning effort、游戏/交互/显式调用/decision 预算以及协议来源(源码、profile、地图/模板快照)的运行。人类与模型分组。需要改变这些条件时建立独立组,再按地图及 trial 配对比较。

- 子集对照先取共同地图和相同 trial 集合,再对每个条件重新计算 `sum(prefix)/sum(total)` 与通关率；不能直接相减全集和子集的 summary,也不直接平均不同 suite 的百分比。独立重复使用独立 suite ID,保留所有重复；同一运行内的 life 不当作独立样本,补跑按每图首个有效 attempt 选择,不代替独立 trial。

- 报告unique maps、map-runs、trial counts和每组总milestones;机制多标签的重叠说明清楚。

- 小规模3次重复用于描述波动,不以温度0保证确定性。


- 无spec/分母为0的运行不能得分;聚合公开excluded_runs,正式全集不允许静默只留有效子集。

- 有有效记录的模型错误保留部分成绩;缺日志/基础设施错误单独统计、补跑。

- 人类与VLM不混在一个聚合组;不同预算/模型/setting/effort也不混组。

## 5. 实现与复算

当前代码已提供 pooled final、同口径 checkpoints/curve;suite结果输出numeric progress_prefix/progress_total方便外部统计,并打印pooled主分数。
运行 [实验操作文档](../usage.md) 的 evaluate 命令会生成新results.json,aggregation字段区分口径。不能只改旧summary中的标题。


## 6. 聚合结果字段索引

| 字段 | 意义 |
| --- | --- |
| summary.progress.final_progress | milestone-weighted final progress |
| summary.progress.completed_milestones / total_milestones | pooled分子/分母 |
| summary.progress.n / excluded_runs / aggregation | 有效运行数、排除数、评分版本 |
| summary.progress.progress@Ts | 时点T的pooled进度 |
| summary.progress.curve.times / mean | 固定分母的pooled曲线 |
| summary.task.success_rate | 独立map-run通关率 |
| summary.budget | 游戏时间、环境交互与显式调用/decision限制的使用情况及终止原因 |
| summary.usage.cost_usd_total / cost_usd_per_run / cost_usage | 实际费用、单次分布及费用覆盖率 |
| summary.usage.input_usage / output_usage | token报告覆盖率,缺失不计作零 |
| summary.integrity | 计划、已采集、可评分数量及日志/时间完整性 |
| summary.call_progress | 按完整模型返回次数的pooled进度及曲线 |
| summary.effort.totals | 跨life全程运动量及缺失数 |
| runs[].progress_prefix / progress_total | 新增数值原始量,方便分组/配对 |
| runs[].progress_max / progress_raw | 单图归一化展示值和prefix/total文本 |
