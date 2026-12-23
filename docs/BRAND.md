# CCmama 品牌资产

孩子端 H5 与后续账号端 / 启动页 / 二维码页共用的视觉规范与素材。改界面、画新图、加页面前先看这里；不要在代码里散落新的色值或未命名的角色图。

## 色彩

CSS 变量定义在 `web/h5/index.html` 的 `:root` 里；账号端（私有仓 `ccmama-cloud`）的 `templates/base.html` 与 `templates/chat.html` 用同一套变量名与色值（跨仓各一份，改色要两边同步）。孩子端与账号端都只有单页内联样式，暂不抽共享 `brand.css`。

| 变量 | 色值 | 用途 |
| --- | --- | --- |
| `--navy` | `#133a73` | 主文字、描边（2–2.5px 实线）、logo 主色 |
| `--navy-deep` | `#0f2f5e` | 主按钮硬投影 |
| `--navy-shadow` | `rgba(19,58,115,.22)` | 卡片/气泡的浅硬投影 |
| `--orange` | `#f5a65b` | 主按钮（开始/暂停大圆按钮、主 CTA） |
| `--orange-deep` | `#e2873a` | 次要强调字（链接、装饰字） |
| `--yellow` | `#fbe08a` | 月亮、难度圆点、CC 标签、进度条已填充 |
| `--yellow-soft` | `#fff3c9` | CC 对话气泡底 |
| `--sky` | `#a7c8f2` | 头发主色、孩子标签 |
| `--sky-soft` | `#e3f0ff` | 孩子对话气泡底、退出聊天按钮 |
| `--paper` | `#fffdf8` | 卡片 / 气泡底 |
| `--cream-light` | `#fffaf0` | 下方对话 sheet 底 |
| 奶油页面底 | `#fff4de`（渐变 `#fff0d3 → #fff4de → #fff8e8`） | 页面背景 |
| `--muted` | `#4a5b7a` | 次要文字（账号端说明、表格表头、提示） |
| `--cream-line` | `#e9d6b4` | 底部抽屉上沿、表格分隔线（暖色线） |
| `--track` | `#f3e7cf` | 用量条 / 进度条轨道 |
| `--error-bg` / `--error-fg` | `#fff1ef` / `#a4372a` | 错误与危险操作提示（配 `--orange-deep` 描边） |
| 黑板色（仅图内使用） | `--teal: #1f4f63`、`--teal-deep: #163d4c`、粉笔字 `#fff3c4` | 黑板场景图与未来课堂向界面 |

渐变端点与装饰色沿用核心色阶，不另立新色：主按钮浅端 `#f9b877`（橙）、账号端 hero 顶 `#164485`（深蓝）、月亮圆点外圈 `#f8d978`（黄）、难度星 `#f2b73d`（黄）。

深蓝描边是这套形象的核心识别，不要改用黑/灰描边；角色图自带描边，界面控件用 CSS 描边与之匹配。

## 形状与排版

- 字体：圆体优先 `ui-rounded, "SF Pro Rounded", "PingFang SC", "Hiragino Sans GB", system-ui, sans-serif`。
- 描边：2px（小药丸）/ 2.5px（气泡、sheet 上沿）/ 4px（大圆按钮）。
- 圆角：药丸 999px；气泡 16–22px；卡片 / 面板 22–26px。
- 投影：贴纸风硬投影（`0 3px 0 var(--navy-shadow)`；主按钮 `0 7px 0 var(--navy-deep)`），不用柔和弥散大阴影。
- 动效：孩子屏是「静默屏」（见 `DESIGN_PRINCIPLES.md`），空闲页面不做动画，不用 `@keyframes` / `requestAnimationFrame`；其他页面可以加动效，但不改角色比例和配色。
- 文案：孩子听到的角色叫 **CC**；品牌 / 应用名 **CCmama**；监督控件沿用 `web/h5/index.html` 里的既有叫法（当前难度、难度−、难度＋、退出聊天、隐藏文本 / 显示文本）。

## 素材目录

### 源图 `brand/`（本地目录，**已 gitignore，不入库**）

原始生成图（1536×1536、2000×2000、2000×1125 或 1125×2000，水印已去除；**不要直接放进页面，也不要提交进仓库**）。`brand/` 只保存在本地，无 git 兜底；需要共享时放私有仓库或对象存储，改动任何源图前先 `cp` 到 `../ccmamaenglish-scratch/` 备份。豆包原始生成图（未去水印、未加工）在 `~/Downloads/ccmamalogo/`。命名规则：`ccmama-<类别>-<含义>.png`，类别取 `logo` / `wordmark` / `banner` / `poster` / `character` / `icon` / `sticker`。含字标的源图共 6 张：`ccmama-logo-lockup-primary.png`、`ccmama-logo-lockup-cream-disc.png`、`ccmama-logo-lockup-portrait.png`、`ccmama-wordmark-crescent.png`、`ccmama-character-reading-tablet.png`、`ccmama-poster-moon-mic.png`；其余 9 张不含字标。

| 文件 | 尺寸 | 内容与用途 |
| --- | --- | --- |
| `ccmama-logo-lockup-primary.png` | 1536×1536 | 奶油圆底主 logo：圆形徽章（CCmama 浅蓝围巾 + 橙色开衫、ABC/C 小气泡 + 黄色月牙）+ CCmama 字标。与其余角色图服装一致，当前 H5 派生物裁自这里 |
| `ccmama-wordmark-crescent.png` | 1536×1536 | 纯字标 + 月牙（白底）。浅色背景页脚 / 文档用 |
| `ccmama-logo-lockup-portrait.png` | 1536×1536 | 半身像 + 月牙光晕 + CCmama 字标（奶油底）。头像 / 简介卡 / 结束页 |
| `ccmama-logo-lockup-cream-disc.png` | 1536×1536 | 奶油圆底上的徽章 + 字标（近白背景） |
| `ccmama-character-mic-hi-abc.png` | 1536×1536 | 拿发光麦克风 + Hi / ABC 气泡，奶油圆底。对话主视觉 |
| `ccmama-character-wave-hello.png` | 1536×1536 | 挥手打招呼（Hello 气泡、星星装饰）。开场 / 欢迎态 |
| `ccmama-character-thinking-ab-card.png` | 1536×1536 | 托腮思考 + AB 卡片 + 灯泡问号气泡。思考 / 等待态 |
| `ccmama-character-thumbs-up-great.png` | 1536×1536 | 竖大拇指 + Great 气泡 + 爱心星星。表扬 / 完成态 |
| `ccmama-character-reading-tablet.png` | 1536×1536 | 闭眼微笑捧着星空平板 + 月牙星星 + 字标。睡前 / 安静 / 结束态 |
| `ccmama-character-turnaround-sheet.png` | 2000×1125 | 角色三视图（正面 / 侧面 / 背面）。做新姿态或动画时的参考 |
| `ccmama-sticker-sheet-poses.png` | 1536×1536 | 2×2 贴纸（Hello 挥手 / Great 托腮 / 双手张开 / 麦克风 ABC），白色贴纸描边。贴纸 / 表情 / 成就图标 |
| `ccmama-icon-set-sheet.png` | 1536×1536 | 9 枚圆形功能图标（头像、月亮麦克风、头像麦克风、CC 字标、头像徽章、麦克风 + CC、头像、ABC 气泡、星星 + 手掌）。做按钮 / 功能入口时从这里裁 |
| `ccmama-character-real-girl.png` | 1500×2000 | 品牌角色真人版：成年女性，蓝色双丸子头配浅蓝色 C 形发夹，圆框眼镜，浅蓝围巾 + 橙色开衫。词条实拍图的固定人物参考图（右下角豆包水印未去） |
| `ccmama-banner-hi-abc.png` | 2000×1125 | 16:9 场景横幅：CCmama 拿麦克风，左右 Hi / ABC 气泡，橙色圆角画框。启动页 / 顶部场景 |
| `ccmama-banner-chalkboard-abc.png` | 2000×1125 | 16:9 场景：CCmama 指着写有 ABC 的黑板。课堂 / 教学模式 |
| `ccmama-poster-moon-mic.png` | 1125×2000 | 竖版海报：月牙 + 气泡 + 半身像 + 字标。启动页 / 分享图 |

### 页面派生图 `web/h5/assets/`

页面只引用这里裁好、透明底、2x 大小的派生图；不要把 `brand/` 源图直接挂进页面。账号端私有仓把 `ccmama-emblem.png` / `ccmama-wordmark.png` 原样拷贝在 `src/ccmama_cloud/static/brand/` 引用，`../freegame/assets/brand/` 也各有一份原样拷贝；源头仍是这里。

| 文件 | 尺寸 | 来源与用途 |
| --- | --- | --- |
| `ccmama-emblem.png` | 480×480 | 裁自 `brand/ccmama-logo-lockup-primary.png` 的圆形徽章（去字标、透明底，保留周围 ABC/C 小气泡）。H5 主角头像 |
| `ccmama-wordmark.png` | 326×63 | 裁自同图字标（透明底）。H5 顶栏 wordmark |

### 授权与使用

- 代码、文档与测试：自许可证变更提交起采用 PolyForm Noncommercial License 1.0.0（见仓库 `LICENSE`；仅限非商业用途，商业用途需作者书面许可；历史版本 `v0.1.0`–`v0.3.0` 仍为 Apache-2.0）。
- **品牌资产不随上述许可证授权**：CCmama 名称、wordmark / logo、角色形象及本仓库 `web/h5/assets/` 下的图片归作者（Sisi，2026）所有，保留所有权利。允许在未修改的本仓库副本中用于个人非商业学习与评估；**未经作者书面许可，不得商用、二次分发、修改或用于其他产品与服务**（详见 `NOTICE`）。
- 源图由 CCmama 作者用豆包生成，右下角的「豆包 AI 生成」水印已全部用局部平滑补全处理掉（含主 logo `ccmama-logo-lockup-primary.png`）。源图只放本地 `brand/`（gitignore），不进公开仓库，仓库里只保留 `web/h5/assets/` 下已裁切、透明底的页面派生图。
- 主对话页主 logo 使用与其余角色图一致的服装（浅蓝围巾 + 橙色开衫）；`ccmama-logo-lockup-cream-disc.png` 是同款服装的另一版圆底徽章 + 字标备选。
- 字标两个 `a` 字形已统一为单层 a：三张锁版、`ccmama-wordmark-crescent.png`、`ccmama-character-reading-tablet.png`、`ccmama-poster-moon-mic.png` 与派生 `ccmama-wordmark.png` 的词尾 `a` 已由生成遗留的双层 a 换成与第一个 `a` 相同的单层字形（词距按第一个 `a`→`m` 对齐）。再生成或重裁字标时保持两个 `a` 一致（`tests/test_brand_wordmark.py` 守护派生图的尺寸与两个 `a` 的像素一致），并同步账号端与 freegame 的副本。
- 改字标字形：从同一张图原位复制第一个 `a` 的矩形原像素贴到词尾 `a` 的位置（不要重新抠 alpha 再合成，会糊），被盖住的旧字形区域用左右两侧背景色按行插值填平。
- 新增页面需要角色图时：从本地 `brand/` 选图 → 裁到只含需要的部分 → 去背景 / 透明化 → 按 2x 显示尺寸导出到该页面的 `assets/` → 在本文件登记一行。
