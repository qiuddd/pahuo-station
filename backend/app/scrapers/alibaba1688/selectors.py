"""1688 页面选择器集中管理：页面结构变化时只改这里（PRD #45/#46）。"""

# --- 人机验证 / 登录检测（PRD #43）---
LOGIN_URL_PATTERN = "login.1688.com"
LOGIN_URL_PATTERNS = (LOGIN_URL_PATTERN, "login.taobao.com",
                      "passport.1688.com", "passport.alibaba.com")
CAPTCHA_URL_PATTERNS = ("slide.1688.com", "captcha", "punish", "verify")
CAPTCHA_TEXTS = ("验证码", "滑动验证", "拖动滑块", "人机验证", "安全验证",
                 "访问异常", "当前访问可能存在风险", "请输入验证")
CAPTCHA_SELECTORS = (
    "iframe[src*='baxia']",
    "#baxia-dialog-content",
    "iframe[src*='captcha']",
    "#baxia-common-dialog",
    ".J_Captcha",
    "#nocaptcha",
)

# --- 商品基本信息 ---
# 2026-09 采样：商品标题在 .title-content h1（页面首个 h1 是公司名，勿用裸 h1）
TITLE = (".title-content h1", "h1.title", ".title-text",
         "h1[class*='title']")
MAIN_IMAGES = (
    "ul.image-list img",
    ".offer-img img",
    "div[name='offer-img'] img",
    "#dt-tab img",
    ".main-image img",
    "img.fd-slider-img",
    ".od-gallery img",
)
PRICE = (".price-text", ".module-pprice .value", "span.value", "div.price")
STOCK = (".amount-sum", ".store-amount", ".mudoselect-numberSummary")
ATTRS_NAME = ("td.de-feature", ".obj-key", ".attribute-item .attr-name")
ATTRS_VALUE = ("td.de-value", ".obj-value", ".attribute-item .attr-value")

# --- 详情描述（常在 iframe / 异步模块中）---
DETAIL_CONTAINER = ("#desc-lazyload-container", ".detail-content",
                    "#mod-detail-description")
DETAIL_IMAGES = ("img[data-src]", "img")

# 等待商品数据出现的标志（任一命中即认为页面主体加载完成）
READY_SELECTORS = ("h1", ".price-text", "ul.image-list img")
