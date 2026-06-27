# 阳光智链大赛数据分析顾问技能 - 实施计划

## 一、概述

### 1.1 背景

**阳光智链（供应链实战沙盘）** 是第七届全国供应链大赛（企业团体赛）的竞赛平台，由中国物流与采购联合会主办、厦门易木科技有限公司提供技术支持。平台模拟光伏产业全球供应链运营，参赛队伍（4人/队，分任供应链总监/生产经理、采购经理、营销经理、物流经理）需要在模拟的一年周期内（每30秒前进一天），完成从选址建厂、原料采购、生产管理、市场投标到物流配送的全链条决策。

### 1.2 当前数据状态

队伍 **SSC-K队**（runId=313, publishId=313）当前处于 **2026年2月1日**（虚拟日期），游戏刚开始运营：
- 初始资金：800万元
- 当前净资产：772.1万元（ROI -3.49%，运营5天已消耗约28万管理费）
- 信用评分：43.45（CCC级），贷款利率50%
- 市场份额：0%（尚未中标）
- 工厂：0座（尚未建厂）
- 库存：0
- 当前事件：华东暴雪（运输延长3天，概率40%）、东欧暴雪（运输延长4天，概率50%）

### 1.3 技能目标

创建一个名为 `ssc-advisor`（阳光智链顾问）的 Skill，能够：
1. 读取 CDP 工具捕获的 runs 目录下的 JSONL 数据文件
2. 解析并综合分析所有比赛数据（财务、投标、供应商、工厂、物流、信用等）
3. 基于当前游戏状态和行业知识，生成**明确、具体、可操作**的下一步行动建议
4. 建议覆盖：策略调整、重点关注领域、机会点识别、风险规避

## 二、比赛核心模型理解

### 2.1 产品体系（BOM结构）

| 成品SKU | 名称 | 原料1（单晶电池片YL1） | 原料2（钢化玻璃YL2） | 原料3（铝合金条YL3） |
|---------|------|----------------------|--------------------|--------------------|
| CP1 | 550W光伏板 | 0.2箱（1200片/箱→240片） | 0.064件（100㎡/件→6.4㎡） | 0.004吨（8米） |
| CP2 | 660W光伏板 | 0.24箱（288片） | 0.076件（7.6㎡） | 0.005吨（10米） |
| CP3 | 780W光伏板 | 0.3箱（360片） | 0.098件（9.8㎡） | 0.006吨（12米） |

### 2.2 评分维度（4大核心KPI）

1. **ROI（投资回报率）**：权重最高，衡量盈利能力
2. **市场占有率**：中标订单量占总市场比例
3. **库存周转率（ITO）**：库存管理效率
4. **准时交货率**：物流履约能力
5. **信用评分**：影响贷款利率和投标信用分

### 2.3 投标评分机制

每个招标单的评分权重不同：
- **价格分**（bidPricePercent）：通常20%-75%
- **交付分**（bidDeliverPercent）：10%-25%
- **合作分**（bidCooperationPercent）：10%-25%
- **信用分**（bidCreditPercent）：5%-30%

海外客户（欧洲、非洲、美洲）信用分权重更高（25%-30%），国内客户价格分权重更高（55%-75%）。

### 2.4 物流体系

| 运输方式 | 代码 | 效率(km/天) | 仓储单价(元/箱) | 集装单价(元/箱) | 最低起运(元) |
|---------|------|-----------|---------------|---------------|------------|
| 铁路运输 | R | 380-450 | 0.79-1.03 | 1.58-2.06 | 10000-28000 |
| 公路快运 | P | 580-800 | 2.34-2.64 | 4.68-5.28 | 1200-6200 |
| 远洋海运 | O | 280-320 | 0.24-0.33 | 0.47-0.65 | 15000-50000 |

### 2.5 原料价格趋势（2026年全年预测）

- **YL1单晶电池片**：波动上涨，1月+4.76%→2月+13.21%→8月+13.86%→12月+20.51%，3月、5月有回调
- **YL2钢化玻璃**：全年下行趋势，1月-7.25%→7月低点-14.78%→年底-0.23%
- **YL3铝合金条**：波动中下行，1月-0.56%→4月低点-17.27%→12月+2.58%

## 三、数据文件与字段映射

| 文件名 | 数据类别 | 关键字段 |
|-------|---------|---------|
| `loadDashboard.jsonl` | 核心仪表盘 | virtualDate, roi, assetsCash, assetsNet, marketShare, cdScore, currentEvents |
| `loadSummarize.jsonl` | 综合概览 | marketShare, assetsNet, roi, overdueQty, deliveryRate, ito |
| `loadTenderBoard.jsonl` | 招标大厅 | tenderId, partyName, cityName, quantity, bidPricePercent, bidDeliverPercent, depositPct, paymentDays, supplyDateTo, skuName, myBidStatus |
| `loadTender.jsonl` | 投标记录 | （中标/投标详情） |
| `loadTenderBid.jsonl` | 投标详情 | （已投标单的出价和得分） |
| `loadTenderOrder.jsonl` | 中标订单 | （已中标订单的交付状态） |
| `loadTenderAnalysis.jsonl` | 投标分析 | （投标竞争分析） |
| `loadCityTender.jsonl` | 城市招标量 | （按月按SKU的城市需求量） |
| `loadTenderQtyMonthly.jsonl` | 月度招标量 | （按月按SKU的总需求量） |
| `loadPublishCity.jsonl` | 可选城市 | cityCode, cityName, countryCode, humanCapability, humanCostValue, unitCost, landPrice, factoryFee（fType=S建厂城市） |
| `loadPublishCustomer.jsonl` | 客户信息 | partyCode, partyName, bidDeliver/Cooperation/Credit/Price权重, approximateQuantity, cityQueries |
| `loadPublishSupplier.jsonl` | 供应商信息 | supplierName, skuCode, cityName, countryCode, unitPrice, capacity, creditValue, qualifiedRate, carryEfficiency, minOrderDays, maxOrderDays, depositPct, stockQty, monthPriceActual |
| `loadSkuPriceFloat.jsonl` | 原料价格预测 | skuCode, monthName, monthFloatGuess, monthPricePct |
| `loadProjectCarrier.jsonl` | 物流商 | carrierName, carrierType(R/P/O), efficiency, unitPriceWa/Cu, lowestChargeCu |
| `loadBom.jsonl` | BOM结构 | productSkuCode, materialSkuCode, materialQty |
| `loadAllFactories.jsonl` | 已建厂 | （工厂详情） |
| `loadCompletedFactories.jsonl` | 已完工工厂 | （完工工厂详情） |
| `loadFactoryProductDetail.jsonl` | 工厂产能 | （产线详情） |
| `loadDailyCash.jsonl` | 日现金流 | assetsCash, cashTotalInflow/Outflow, cdScore, dailyVdate |
| `loadFinanceDailyDetail.jsonl` | 财务明细 | （收支明细） |
| `loadReportProfitAndInvest.jsonl` | 利润与投资 | runDaily(roi/roe/totalIncome/totalExpense/marketShare), investDetails, reportProfit |
| `loadReportAssetData.jsonl` | 资产报表 | （资产详情） |
| `loadCreditScoreDetail.jsonl` | 信用评分 | csTotal, csLiabilities, csAssetsCash, csIto, csMarketShare, csLogistics, csBid, csExtend, crName, interstPercent |
| `loadPaymentCenter.jsonl` | 应付账款 | （待付款项） |
| `loadAccountsReceivable.jsonl` | 应收账款 | （待收款项） |
| `loadLogisticOrders.jsonl` | 物流订单 | （运输中订单） |
| `loadLogisticPlanningOrders.jsonl` | 物流计划 | （待发货计划） |
| `loadWarehouseAndCarryPlans.jsonl` | 仓储计划 | （仓储规划） |
| `loadOrderAnalysis.jsonl` | 订单分析 | （订单履约分析） |
| `loadPurchaseStatistic.jsonl` | 采购统计 | （原料采购统计） |
| `loadProNodeTypes.jsonl` | 项目节点 | （生产节点类型） |
| `loadPeriodCityTenderAndTaskDetail.jsonl` | 期间招标与任务 | （阶段性任务） |
| `loadMapIndustrialByRunId.jsonl` | 产业地图 | （工厂/供应商/客户分布） |
| `loadRunLocationByType.jsonl` | 位置标注 | （地图标记点） |
| `loadProjectMapRegionSimple.jsonl` | 区域地图 | （区域简化信息） |
| `loadProjectCarrierCache.jsonl` | 物流缓存 | （物流商缓存数据） |

## 四、技能设计方案

### 4.1 技能基本信息

- **技能名称**：`ssc-advisor`（阳光智链供应链决策顾问）
- **触发条件**：当用户提到"阳光智链分析"、"比赛建议"、"ssc分析"、"供应链沙盘"、"下一步操作"、"投标策略"，或提供 runs 目录路径要求分析时
- **输入参数**：`run_dir`（runs 目录路径，默认自动检测最新目录）
- **输出格式**：结构化中文报告，包含数据摘要 + 分模块行动建议

### 4.2 技能架构

技能将通过 `skill-creator` 创建，核心包含：

1. **技能描述文件（SKILL.md）**：定义触发条件、使用方式、分析框架
2. **数据分析脚本（analyze.py）**：Python 脚本读取 JSONL 文件，解析并结构化所有数据
3. **分析提示词模板**：指导 LLM 基于结构化数据生成建议

但由于 Skill 的运行机制是基于提示词引导 Agent 执行任务，而不是直接运行脚本，技能设计应遵循 SenseNova Skills 的模式：
- SKILL.md 作为入口，包含触发描述和详细的分析指引
- 利用 Agent 自身的代码执行能力，编写临时分析脚本读取 JSONL 数据
- 基于分析结果生成建议

### 4.3 分析框架（8大模块）

技能将按以下模块进行系统分析，每个模块输出具体可操作的建议：

#### 模块1：经营总览与战略定位
- 当前ROI、净资产、现金状况评估
- 信用等级与融资能力评估
- 所处阶段（开局/中期/后期）判断
- 整体战略方向建议（激进/稳健/保守）

#### 模块2：投标策略建议
- **待投标单优先级排序**：综合考虑价格权重、信用权重、交付期限、保证金比例、付款账期
- **目标客户推荐**：基于当前信用分状况匹配适合的客户类型（国内价格敏感型 vs 海外信用敏感型）
- **SKU选择建议**：CP1/CP2/CP3的利润空间和产能需求对比
- **定价策略指导**：基于原料成本估算合理报价区间
- **风险订单预警**：交付期紧张、保证金过高、账期过长的订单

#### 模块3：工厂选址与生产规划
- **建厂城市推荐**：综合人力成本、人力效率、地价、工厂建设费、靠近目标市场程度
- **产能规划建议**：根据已中标/拟中标订单量确定产能规模
- **生产排程建议**：根据订单交付期安排生产优先级
- **国内外布局策略**：国内低成本 vs 海外贴近市场的权衡

#### 模块4：原料采购策略
- **三种原料（YL1/YL2/YL3）采购时机建议**：基于月度价格波动预测
- **供应商选择推荐**：综合单价、信用值、合格率、产能、交货期、库存水平
- **采购量计算**：基于BOM和生产计划反推原料需求量
- **锁价/现货建议**：价格上涨期签协议锁价 vs 价格下跌期按需采购
- **国内外供应商选择**：成本 vs 物流时效 vs 合格率权衡

#### 模块5：物流与仓储规划
- **运输方式选择**：铁路/公路/海运的成本-时效权衡（结合目的地距离和交付期）
- **物流商推荐**：基于效率和单价的对比
- **仓储布局建议**：工厂仓 vs 中转仓
- **特殊事件应对**：暴雪等天气事件对运输时效的影响及预案

#### 模块6：财务与现金流管理
- **现金流预测**：运营成本、采购支出、投标保证金、回款周期
- **融资建议**：是否需要贷款、贷款规模、利率成本评估
- **应收账款管理**：关注付款账期长的客户
- **成本控制**：固定运营成本管控（每厂每天9000元运营费）

#### 模块7：信用分提升路径
- **当前信用分短板分析**：从csAssetsCash/csIto/csMarketShare/csLogistics/csBid/csExtend各维度找出薄弱项
- **提升优先级**：快速提分项（如按期交货、及时付款）vs 长期建设项（如市场份额）
- **信用等级目标**：CCC→B→A→S的升级路径与利率优惠

#### 模块8：风险预警与机会识别
- **紧急风险**：现金流断裂、订单逾期、库存积压
- **事件风险**：天气事件、价格波动、供应商断供
- **竞争机会**：竞争对手放弃的订单、价格低点采购窗口、高信用分客户蓝海
- **阶段转换提醒**：季度节点暂停时的策略调整要点

### 4.4 建议输出格式

每个建议必须遵循以下格式：
```
### 【优先级】建议标题
- **现状/问题**：基于数据的具体描述（含数值）
- **建议行动**：明确的操作步骤（做什么、怎么做、什么时候做）
- **预期效果**：执行后的量化预期
- **风险提示**：可能的负面后果及应对
```

优先级分为：🔴紧急（立即执行）、🟡重要（本阶段内执行）、🟢关注（持续关注/准备）

## 五、实施步骤

### Step 1：调用 skill-creator 创建 ssc-advisor 技能
- 使用 Skill 工具调用 `skill-creator`
- 提供完整的技能描述、触发条件、分析框架
- 由 skill-creator 生成符合规范的技能目录和 SKILL.md

### Step 2：在 SKILL.md 中嵌入完整的领域知识和分析指引
SKILL.md 将包含：
1. 触发词和描述
2. 阳光智链大赛业务模型说明（BOM、评分、投标机制、物流等）
3. 数据文件字段映射表
4. 8大分析模块的详细分析指引
5. 建议输出格式规范
6. 分析脚本编写指引（Python读取JSONL模板）

### Step 3：验证技能可用性
- 在当前 runs 目录上测试技能
- 确认能生成完整的行动建议报告

## 六、关键决策点

1. **技能不硬编码具体数据路径**：技能应支持用户指定任意 runs 目录，默认自动寻找最新目录
2. **分析逻辑通过提示词+Agent代码执行实现**：不预编译分析脚本，而是引导Agent在调用时编写针对性的Python分析脚本读取JSONL数据，这样更灵活适应不同数据状态
3. **领域知识内嵌于SKILL.md**：将BOM、评分权重逻辑、物流成本计算等领域知识写入SKILL.md的指引中，让Agent在生成建议时使用这些知识
4. **建议必须基于实际数据**：所有建议都必须引用具体数据值，禁止空泛建议

## 七、文件清单

创建的技能将位于技能目录下（由 skill-creator 管理），主要包含：
- `SKILL.md`：技能主文件，包含触发条件、分析框架、领域知识、输出规范

不修改项目现有代码文件。
