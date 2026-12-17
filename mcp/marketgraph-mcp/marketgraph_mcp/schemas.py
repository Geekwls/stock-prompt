"""21 个 MCP 工具的 JSON Schema 定义（供 tools/list 声明）。"""

AVAILABLE_TOOLS = [
    {
        "name": "get_stock_quote",
        "description": "获取 A 股个股实时行情、PE(TTM)、PB、总市值、流通市值、换手率与五档盘口（支持代码或中文名，毫秒级直连）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "股票代码或简称，例如 '300308', '000938.SZ', 'sh600519', '贵州茅台'",
                }
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "get_stock_kline",
        "description": "获取 A 股个股 750 日 (3年) 连续前复权日K线、全套均线矩阵 (MA20/50/120/250/500)、3年宏观时空坐标、内存无损周线共振与三层威科夫时空模型（宏观牛熊阶段+周线大势+微观60日交易区间与量价触发），供 full/reduced/event 数据模式裁定",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "股票代码或中文名，例如 '300308', '中际旭创'",
                },
                "count": {
                    "type": "integer",
                    "description": "K 线根数，默认 750 (整整3年宏观时空，含MA120/MA250/MA500两年线与周线共振)；支持 20 至 800 根自由调节",
                    "default": 750,
                    "minimum": 20,
                    "maximum": 800,
                },
                "compact": {
                    "type": "boolean",
                    "description": "是否开启 Token 瘦身精简模式（默认 true，附最近30日K线、3年宏观时空坐标与周线共振指标，节省85% Token；传 false 则返回全量日线数组）",
                    "default": True,
                },
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "get_stock_timeline",
        "description": "获取 A 股个股当日分时全景、分时均价线 (VWAP)、盘中量能脉冲时刻与 9:25 集合竞价承接力（支持代码或中文名）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "股票代码或中文名，例如 '301489', '贵州茅台', '中际旭创'",
                }
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "get_index_kline",
        "description": "获取核心指数（上证指数/深证成指/创业板指/中证全指/沪深300）最近 N 个交易日的收盘、逐日涨跌幅、ATR14、MA5/20/60 与 20 日高低点，确定性直连腾讯指数日K网关（ATR14 支撑盘前 Z_ATR 判档，均线与高低点支撑空间点位测算；直供5日轮动全窗口指数强弱与个股 L4 宽基基准）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "indices": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "指数列表，支持 SHCI/SZCI/CYB/CSIALL/HS300 或中文别名（上证指数/深成指/创业板指/中证全指/沪深300），省略默认返回前四个",
                },
                "count": {
                    "type": "integer",
                    "description": "交易日数量，默认 21；最大 130 (覆盖 L4 的 120 日相对强度窗口；count>=15 时输出 ATR14，count>=20 时 MA20 与 20 日高低才有效)",
                    "default": 21,
                    "minimum": 2,
                    "maximum": 130,
                },
            },
        },
    },
    {
        "name": "get_market_breadth",
        "description": "获取全市场广度 N 个交易日序列：最新交易日为精确上涨/下跌/平盘家数与红盘率（东财涨跌分布快照），历史交易日以涨停/炸板/跌停池与沪指涨跌幅替代并通过 breadth_precision 显式标注精度（不估算）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "description": "交易日窗口，默认 5",
                    "default": 5,
                    "minimum": 2,
                    "maximum": 10,
                },
            },
        },
    },
    {
        "name": "get_market_sentiment",
        "description": "获取全市场情绪总分指标（两市成交总额、涨停家数、炸板家数、真实炸板率、最高连板高度）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date_str": {
                    "type": "string",
                    "description": "交易日期，格式 YYYYMMDD 或 YYYY-MM-DD，省略则为当天",
                    "pattern": "^[0-9]{8}$|^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                }
            },
        },
    },
    {
        "name": "get_limit_up_ladder",
        "description": "获取今日或指定交易日的 A 股连板天梯分布（各连板高度数量、领航龙头标的与所属行业）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date_str": {
                    "type": "string",
                    "description": "交易日期，格式 YYYYMMDD 或 YYYY-MM-DD，省略则为当天",
                    "pattern": "^[0-9]{8}$|^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                }
            },
        },
    },
    {
        "name": "get_sector_limit_quality",
        "description": "获取行业板块当日或指定交易日的触板结构：涨停/炸板清单、板块炸板率与封板质量 Q=(1-板块炸板率)×100（触板<3家记 null）。涨停池/炸板池 hybk 行业字段为 ≤4 字缩写（如\"农产品加工\"→\"农产品加\"），本工具在确定性层完成前缀安全匹配与多板块歧义剔除，杜绝按板块全称精确匹配漏票导致的板块炸板率失真",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sector": {
                    "type": "string",
                    "description": "东财行业板块 BK 代码或中文名，例如 '保险'、'农产品加工'、'BK1036'（半导体）。仅接受行业板块（含一二三级行业，名称可能带Ⅱ/Ⅲ后缀）；概念/题材板块无 hybk 归属，不支持。传入无法识别的板块时，错误信息会附上 available_industry_boards 全量可用清单",
                },
                "date_str": {
                    "type": "string",
                    "description": "交易日期，格式 YYYYMMDD 或 YYYY-MM-DD，省略则为当天",
                    "pattern": "^[0-9]{8}$|^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                }
            },
            "required": ["sector"],
        },
    },
    {
        "name": "get_sector_fund_flow",
        "description": "获取 A 股全行业板块主力资金净流入榜、流出榜、涨幅榜、跌幅榜及领涨龙头股票；days>1 时对流入/流出榜板块回补 N 日主力净流入历史与趋势定性（直供复盘与5日轮动资金迁移）。口径声明：主源为东财行业板块（sector_taxonomy=eastmoney_industry，history/cum_net_inflow_billion/fund_flow_trend 资金延续字段仅在此口径下提供）；东财主源不可用时自动降级为同花顺行业口径（sector_taxonomy=ths_industry，板块名与统计口径为另一体系且粒度更粗，data_status=partial，无资金延续字段并置 history_unavailable=true）。做跨时点资金延续对比前必须核对两次采集的 sector_taxonomy 一致，否则结论不可复现",
        "inputSchema": {
            "type": "object",
            "properties": {
                "count": {
                    "type": "integer",
                    "description": "返回的行业板块数量，默认 20；days>1 时上限 12",
                    "default": 20,
                    "minimum": 1,
                    "maximum": 100,
                },
                "days": {
                    "type": "integer",
                    "description": "主力资金流历史天数，默认 1（仅当日）；支持 2-10 日回补",
                    "default": 1,
                    "minimum": 1,
                    "maximum": 10,
                },
            },
        },
    },
    {
        "name": "get_sector_kline",
        "description": "获取东财行业板块指数日K序列（主源为完整OHLCV+成交额：板块 MA5/10/20/60、5/20/60日区间涨幅、20/60日高低点、最新/前一日成交额与量比 amount_ratio_1d；主源不可用自动兜底收盘序列+主力净额口径。支持板块代码 BK1036 或中文板块名，直供个股 L4 行业基准、daily-review 资金延续 V 项与板块强度证据）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sector": {
                    "type": "string",
                    "description": "板块代码 (如 BK1036) 或中文板块名 (如 半导体)；板块代码可先经 get_sector_fund_flow 查询",
                },
                "count": {
                    "type": "integer",
                    "description": "交易日数量，默认 130 (覆盖 L4 的 120 日相对强度窗口)",
                    "default": 130,
                    "minimum": 20,
                    "maximum": 250,
                },
            },
            "required": ["sector"],
        },
    },
    {
        "name": "get_basket_index",
        "description": "以腾讯前复权日K构造等权篮子指数（日度再平衡口径，披露成分覆盖度与失败清单）：东财板块指数网关不可用时的合规代理序列（如保险 BK0735 仅6只成分股），也可用于主线篮子相对强度对照；构造序列只能用于方向性对照，不得用于精确评分阈值（使用边界见公共研究契约）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "stocks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "成分股列表（2-10 个，支持代码或中文名），如 ['601318','601628','601601','601366']",
                },
                "count": {
                    "type": "integer",
                    "description": "交易日数量，默认 20",
                    "default": 20,
                    "minimum": 5,
                    "maximum": 60,
                },
            },
            "required": ["stocks"],
        },
    },
    {
        "name": "get_longhubang_detail",
        "description": "获取 A 股交易所公开龙虎榜席位明细（全市场当日上榜概览或指定个股前5大买卖席位穿透，支持代码或中文名）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "股票代码或中文名，例如 '301489', '思泉新材'，省略时返回全市场龙虎榜概览",
                },
                "date_str": {
                    "type": "string",
                    "description": "交易日期 YYYYMMDD 或 YYYY-MM-DD，省略则为最新交易日",
                    "pattern": "^[0-9]{8}$|^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                },
            },
        },
    },
    {
        "name": "get_company_quality",
        "description": "获取 A 股个股基本面质量财务指标（营收/净利同比、ROE、毛利率、负债率）、商誉占比、限售解禁日与审计意见状态（支持代码或中文名）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "股票代码或中文名，例如 '301489', '思泉新材'",
                }
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "get_preopen_context",
        "description": "获取 A 股盘前推演标准化上下文证据包：聚合核心指数 T-1 收盘/涨跌/ATR14/均线点位、两市量能偏离度与 5 日均量比 volume.ratio_5d、情绪总分、连板梯队摘要与市场广度红盘率（无买卖倾向黑箱，统一标准化信封返回）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "indices": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "核心指数代码或简称列表，默认 ['SHCI', 'SZCI', 'CYB', 'CSIALL']",
                },
                "date_str": {
                    "type": "string",
                    "description": "可选基准日期 YYYYMMDD 或 YYYY-MM-DD，省略默认为最新/T-1日",
                    "pattern": "^[0-9]{8}$|^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                },
                "sectors": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选前序重点关注板块列表，支持板块中文名或 BK 代码",
                },
            },
        },
    },
    {
        "name": "get_close_review_context",
        "description": "获取 A 股收盘复盘标准化上下文证据包：聚合收盘核心指数表现、全市场量能与真实炸板率、全市场红盘率分布、主力资金流入前列板块及领涨板块封板质量（标准化证据，带缺失审计）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date_str": {
                    "type": "string",
                    "description": "交易日期 YYYYMMDD 或 YYYY-MM-DD，省略默认为最新收盘日",
                    "pattern": "^[0-9]{8}$|^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                },
                "top_sectors_count": {
                    "type": "integer",
                    "description": "主力资金流入前 N 个板块，默认 5",
                    "default": 5,
                    "minimum": 1,
                    "maximum": 20,
                },
            },
        },
    },
    {
        "name": "get_rotation_context",
        "description": "获取 A 股 5 日板块轮动标准化上下文证据包：聚合近 N 个交易日板块主力资金连续迁移矩阵、核心指数走势基准、全市场情绪序列、SEI 六项输入及来源，以及四层判定输入区块（timeframe_inputs / rotation_effectiveness_inputs / leader_core_inputs / migration_rankings / rotation_state_inputs）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "description": "交易日窗口天数，默认 5",
                    "default": 5,
                    "minimum": 2,
                    "maximum": 10,
                },
                "sector_count": {
                    "type": "integer",
                    "description": "监控主力资金板块数量，默认 10",
                    "default": 10,
                    "minimum": 5,
                    "maximum": 30,
                },
            },
        },
    },
    {
        "name": "get_stock_diagnostic_context",
        "description": "获取 A 股个股分型诊断证据包：聚合行情、财务、分时、席位与双基准，并预计算 full/reduced/event 数据模式、生态模型、威科夫适用性和持仓场景",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "股票代码或中文名，例如 '300308', '中际旭创'",
                },
                "benchmark": {
                    "type": "string",
                    "description": "对标基准指数代码，默认 'CSIALL'（中证全指）或 'SHCI'（上证指数）",
                    "default": "CSIALL",
                },
                "sector": {
                    "type": "string",
                    "description": "所属行业板块名称或 BK 代码；提供后用于行业基准和 full 模式判定",
                },
                "archetype_hints": {
                    "type": "object",
                    "description": "可核验的分型线索，例如 limit_up_streak、sector_role、days_listed、event_driven、dividend_yield；不得填写猜测",
                },
                "position_context": {
                    "type": "object",
                    "description": "用户状态：position_state、cost_price、position_ratio、holding_horizon、risk_tolerance",
                },
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "save_artifact",
        "description": "校验并不可变保存标准研究 Artifact；同一 snapshot_id 不允许覆盖",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact": {"type": "object", "description": "符合 contracts/artifacts Schema 的完整 Artifact"},
            },
            "required": ["artifact"],
        },
    },
    {
        "name": "load_artifact",
        "description": "按 snapshot_id 精确读取，或按类型、交易日、标的读取最新标准 Artifact",
        "inputSchema": {
            "type": "object",
            "properties": {
                "snapshot_id": {"type": "string"},
                "artifact_type": {"type": "string", "enum": ["prediction", "auction", "close_actual", "daily_score", "rotation", "stock_diagnostic", "evidence"]},
                "trading_date": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
                "subject": {"type": "string", "description": "个股代码等 subject.id"},
            },
        },
    },
    {
        "name": "evaluate_prediction",
        "description": "将 prediction/auction Artifact 与同交易日 close_actual Artifact 对齐，计算 Brier、方向命中、板块 Top3 命中和点位触碰",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prediction_snapshot_id": {"type": "string"},
                "actual_snapshot_id": {"type": "string"},
            },
            "required": ["prediction_snapshot_id", "actual_snapshot_id"],
        },
    },
    {
        "name": "render_report",
        "description": "把标准 Artifact 渲染为可分享 Markdown，或把完整 report_data 渲染为金融研报风 PNG 长图",
        "inputSchema": {
            "type": "object",
            "properties": {
                "snapshot_id": {"type": "string"},
                "report_type": {"type": "string", "enum": ["prediction", "daily", "rotation", "stock"]},
                "report_data": {"type": "object", "description": "PNG 模式所需的完整报告卡数据"},
                "theme": {"type": "string", "enum": ["light", "dark"], "default": "light"},
                "output_format": {"type": "string", "enum": ["png", "markdown"], "default": "png"},
                "output_name": {"type": "string", "description": "安全文件名；输出目录固定为用户报告目录"},
            },
        },
    },
]
