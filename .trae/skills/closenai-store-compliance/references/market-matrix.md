# 市场核查矩阵

> 最近研究基线：2026-12-08。此文件只提供检索起点和条件判断，不是现行法规数据库或法律意见。每次使用必须复查官方原文、生效日、阈值、过渡条款及项目真实数据流。

## 1. Apple 与收费基线

优先核查 Apple 官方审核指南、App Store Connect 帮助和税务/协议页面。

- App Review Guidelines：https://developer.apple.com/app-store/review/guidelines/
- 账号删除：https://developer.apple.com/help/app-review/guideline-reference/5-1-1-account-deletion
- 销售范围：https://developer.apple.com/cn/help/app-store-connect/manage-your-apps-availability/manage-availability-for-your-app-on-the-app-store/
- 中国大陆 App 信息与 ICP：https://developer.apple.com/cn/help/app-store-connect/reference/app-information/app-information
- 中国大陆 AI/安全评估信息：https://developer.apple.com/help/app-store-connect/manage-compliance-information/view-china-mainland-compliance-information/
- App 隐私：https://developer.apple.com/cn/app-store/app-privacy-details/

核查重点：

1. 付费 App 协议、银行、税务和开发者主体；
2. 数字内容使用 IAP，订阅披露、恢复购买和取消路径完整；
3. 支持账号创建的 App 提供 App 内账号删除；
4. 隐私标签、隐私清单、SDK 与实际数据行为一致；
5. AI 生成内容有与形态匹配的过滤、举报、处置和客服机制；
6. 年龄分级如实申报约会/恋爱、用户生成内容、暴力、自伤等场景；
7. 中国区 AI 备案/模型授权/安全评估材料单独核验；
8. 佣金比例和小企业计划不得沿用旧文章，必须查最新协议与 Apple 公告。

## 2. 中国大陆

### 备案与电信

- 工信部 App 备案通知：https://www.gov.cn/zhengce/zhengceku/202308/content_6897341.htm
- 域名、网站、App 备案需分别核对；App 使用的域名/IP 等资源应真实填报。
- 已有网站备案时，通常是补充 App 信息而非重复主体备案，但以接入商和通信管理局要求为准。
- 境外主体、境外接入或境内外混合架构不能直接套用境内公司流程。
- ICP 备案不等于 ICP 经营许可证；自营自有数字服务并通过 IAP 收费，不当然需要 EDI/ICP 许可。第三方入驻、公开内容平台、交易撮合等需重新判断。
- 公安联网备案、等级保护、日志和网络安全义务另行核实。

### AI 与内容

- 拟人化互动服务办法，2026-07-15 施行：https://www.cac.gov.cn/2026-04/10/c_1777558395078289.htm
- 生成式 AI 暂行办法：https://www.cac.gov.cn/2023-07/13/c_1690898327029107.htm
- AI 生成合成内容标识办法：https://www.cac.gov.cn/2025-03/14/c_1743654684782215.htm
- CAC 生成式 AI 备案公告：https://www.cac.gov.cn/2026-11/20/c_1796918603542950.htm

判断线索：

- 持续情感照护、陪伴、支持，模拟人格、思维或沟通风格，可能构成拟人化互动；与是否恋爱无关。
- 上线拟人化服务或增设功能、算法备案、安全评估、年度核验等义务需分别核对。
- 大型用户规模阈值不是小规模豁免线，必须阅读具体条款。
- 未成年人虚拟亲密关系限制、未成年人模式、极端情绪干预、连续使用提醒、退出、记录复制删除、投诉申诉均可能相关。
- 调用已备案模型不代表应用自动完成登记/备案；核对模型备案号、授权链和应用自身地方登记路径。
- AI 文本显式/隐式标识及导出场景不能因无公开广场而全部忽略。

### 个人信息与出境

- 个人信息保护法：http://www.npc.gov.cn/npc/c2/c30834/202108/t20210820_313088.html
- 数据跨境规定：https://www.cac.gov.cn/2024-03/22/c_1712776611775634.htm
- 网络数据安全管理条例：https://www.gov.cn/zhengce/zhengceku/202409/content_6977767.htm

情绪/健康/日记和不满 14 周岁未成年人信息可能构成敏感个人信息。核查单独同意、特别告知、影响评估、监护人同意、供应商管理和出境机制。出境阈值、累计口径、自贸区负面清单与豁免必须按最新规定计算。

## 3. 欧洲、北美

### 欧盟/EEA

- GDPR：https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32016R0679
- AI Act 第 50 条：https://ai-act-service-desk.ec.europa.eu/en/ai-act/article-50
- 消费者权利指令：http://publications.europa.eu/resource/cellar/51fedfcf-7025-11ea-a07e-01aa75ed71a1.0006.03/DOC_1
- DSA：https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32022R2065

核查合法基础、权利响应、处理记录、DPA、跨境 SCC/充分性、泄露流程；境外控制者第 27 条代表；DPO/DPIA 触发条件。AI 交互告知和生成内容标识按 provider/deployer 角色判断。数字服务 14 天撤回权例外需要提前履行的请求、确认等证据。DSA 托管、通知机制、联系点、境外代表和企业规模豁免分别判断。EEA 三国纳入状态另查。

### 美国

- FTC COPPA：https://consumer.ftc.gov/articles/protecting-your-childs-privacy-online
- 加州 CCPA 门槛：https://oag.ca.gov/PRIVACY/CCPA
- 华盛顿 MHMD：https://law.justia.com/codes/washington/title-19/chapter-19-373/section-19-373-010/
- FTC 健康泄露规则：https://www.govinfo.gov/content/pkg/CFR-2025-title16-vol1/xml/CFR-2025-title16-vol1-part318.xml

没有统一联邦 AI 陪伴牌照，但需检查儿童隐私、联邦/州自动续费、欺骗性健康或隐私声明、州综合隐私法。心理健康数据、未成年人聊天机器人和健康泄露可能有独立且较低的门槛。HIPAA 不因处理健康相关词就自动适用。逐州检查目标用户集中州，不把 CCPA 收入阈值套到所有州。

### 加拿大

- PIPEDA：https://www.priv.gc.ca/en/privacy-topics/privacy-laws-in-canada/the-personal-information-protection-and-electronic-documents-act-pipeda/pipeda_brief/
- 泄露指南：https://www.priv.gc.ca/en/privacy-topics/business-privacy/breaches-and-safeguards/privacy-breaches-at-your-business/gd_pb_201810/
- 魁北克 Law 25：https://www.cai.gouv.qc.ca/protection-renseignements-personnels/sujets-et-domaines-dinteret/principaux-changements-loi-25
- 魁省法语合同：https://www.oqlf.gouv.qc.ca/francisation/entreprises/contrats-adhesion.html

核查同意、问责、访问更正、供应商、泄露记录与重大损害报告；魁省隐私负责人、跨境评估、严重事件通报和法语要求。

## 4. 东南亚

| 市场 | 核查线索与官方起点 |
|---|---|
| 印尼 | PSE 注册原则上在运营前办理，境外主体路径及最新豁免需核实；PDP 泄露通常 3×24 小时通知。https://jdih.komdigi.go.id/ 、https://peraturan.bpk.go.id/Details/229798/uu-no-27-tahun-2022 |
| 越南 | 核查 91/2025/QH15、356/2025/NĐ-CP、数据保护人员、影响评估和跨境档案；首次跨境后 60 日提交口径及中小/初创豁免需按主体确认。 |
| 新加坡 | 指定并公开 DPO；可通知泄露确定后 3 个日历日内报 PDPC；跨境确保可比保护。https://www.pdpc.gov.sg/ |
| 泰国 | 境外控制者在泰提供服务或监测行为时原则上需泰国代表，窄豁免除外；风险泄露 72 小时。核查 PDPA 官方合并文本。 |
| 马来西亚 | 特定境外控制者可能需当地代表；2025 修订涉及 DPO、泄露通报，核实最新门槛和登记。https://www.pdp.gov.my/ |
| 菲律宾 | DPO、安全措施和 72 小时可报告泄露流程；系统登记取决于员工、敏感数据规模或高风险等条件。https://privacy.gov.ph/ |

## 5. 大洋洲与拉美

### 澳大利亚、新西兰

不要沿用上一批欧美结论。核查澳大利亚 Privacy Act/APP、儿童与未成年人、泄露通报、跨境披露和供应商责任；新西兰 Privacy Act 2020、隐私专员、泄露通知和跨境规则。

### 巴西

- LGPD：https://www2.camara.leg.br/legin/fed/lei/2018/lei-13709-14-agosto-2018-787077-publicacaooriginal-156212-pl.html
- ANPD 泄露通报：https://www.gov.br/anpd/pt-br/canais_atendimento/agente-de-tratamento/comunicado-de-incidente-de-seguranca-cis/comunicacao-de-incidentes-de-seguranca

核查 DPO 及小型/低风险豁免、儿童青少年监护人同意、安全事件通常 3 个工作日报 ANPD 的适用条件、远程服务 7 日反悔权。

### 墨西哥

2025 年新个人数据保护法及主管机构改革需重新核查，不得继续沿用 INAI 旧流程。准备简化/完整隐私公告、ARCO、同意、安全和事件通知；自动续费消费者规则另查。

### 阿根廷、智利、哥伦比亚

- 阿根廷：核查 RNBD 登记是否覆盖实际数据库/报告业务、当地代表和未成年人规则。
- 智利：Ley 21.719 的生效日被 21.855 调整为 2027-10-15；使用前再次核对是否又有修订。https://www.bcn.cl/leychile/navegar?idNorma=1230520&tipoVersion=0
- 哥伦比亚：隐私政策、事先明示同意、ARCO；达到资产等门槛时核查 RNBD 登记和更新；消费者撤回权及例外另查。

## 6. 本项目已知线索，使用时必须重新验证

2026-12-08 静态核查发现，以下问题可能仍存在：

- `frontend/src/config/links.ts` 指向 closenai.app 的 privacy/terms，线上曾有运营主体、部署区域、法域和管辖地占位符；
- 隐私政策曾写注销后 30 天冷静期，但 `backend/services/auth_service.py` 的实际流程是立即失效并异步物理删除；
- 注销账号不会自动取消 Apple 订阅，需检查是否已有明确提示和管理订阅入口；
- 关系等级为初识/熟悉/知己/至交，内部注释明确无恋爱含义；ADR 排除角色库、恋爱向称呼和浪漫叙事，但仍有 AI companion/friend 英文文案；
- 主动消息、长期记忆、情绪分析和关系成长可能构成持续情感互动，不能因非恋爱产品排除拟人化办法；
- 已有数据导出、AI 处理同意台账、Apple 登录、账号删除、收据校验和退款通知等基础；
- 年龄门控、未成年人模式、AI 单条输出举报、完整紧急联系人和防沉迷需按最新代码复核。

核查时以当前代码和已部署版本为准。若上述问题已修复，应更新或删除对应线索，不要重复报告。
