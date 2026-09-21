---
name: "AI News Aggregator"
version: "1.0.0"
product: "AI 资讯聚合器"
framework: "Python + Jinja2 static HTML"
designSource:
  formatReference: "google-labs-code/design.md"
  localScope: "ai-news-aggregator"
tokens:
  color:
    background: "#F6F7F9"
    surface: "#FFFFFF"
    text: "#1F2933"
    textBody: "#394653"
    muted: "#65717F"
    line: "#D9DEE5"
    accent: "#0F766E"
    accentStrong: "#0F625B"
    tagBg: "#EEF6F4"
    codeBg: "#EEF0F3"
  typography:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"Segoe UI\", \"PingFang SC\", \"Microsoft YaHei\", sans-serif"
    body: "15px / 1.5"
    title: "28px / 1.2 / 750"
    sectionTitle: "18px / 1.3 / 700"
    itemTitle: "16px / 1.45 / 700"
    meta: "13px / 1.4"
    tag: "12px / 1"
  layout:
    contentMax: "1120px"
    pageGutter: "16px"
    topbarPadding: "28px clamp(18px, 4vw, 56px) 18px"
    listGap: "0"
    itemPadding: "16px"
    itemGap: "16px"
  radius:
    list: "8px"
    tag: "999px"
    code: "5px"
  elevation:
    default: "none"
---

# AI 资讯聚合器设计规范

## Overview

AI 资讯聚合器是本地生成的静态日报页面，不是营销网站，也不是复杂后台。它的核心任务是把最近抓取、摘要和打分后的 AI/技术资讯整理成一个可快速阅读的 Top10 列表：标题可信、摘要可扫、来源清楚、标签轻量、更新时间透明。

设计应接近“简洁的研究员日报”和“阅读型信息面板”的混合：克制、清晰、可连续阅读。不要套用 AI 产品常见的紫蓝渐变、发光卡片、巨大 hero、聊天机器人插画或 Tailwind 默认模板感。

## Product Shape

当前页面由 `src/ai_news/render.py` 里的 Jinja2 模板和 `STYLE_CSS` 生成，输出到 `public/index.html`、`public/days/*.html` 和 `public/assets/style.css`。

重要维护规则：

- 设计和样式变更优先改 `src/ai_news/render.py`，因为 `public/assets/style.css` 是生成产物。
- `public/index.html` 可用于检查当前渲染效果，但不要把它当成长期样式源。
- 页面应保持无前端框架、无构建依赖、可直接静态托管。

## Design Principles

1. **阅读效率优先**：用户打开页面后应立刻看到今天日期、Top 数量、来源数量、生成时间和资讯列表。
2. **来源透明**：每条新闻必须保留来源、时间、score、importance 等元信息，让排序依据可被审视。
3. **摘要比装饰重要**：摘要应有舒适行高和足够对比度，避免把视觉重量放到背景、图案或动画上。
4. **标签是辅助索引**：标签用于快速识别来源类型和主题，不应抢过标题和摘要。
5. **轻量静态优先**：页面可以在本地和简单 HTTP server 中快速打开，不引入远程字体、图标库或客户端 JS。
6. **中英文混排稳定**：新闻标题和摘要可能中英文混合，字体栈要覆盖系统中文字体，避免只使用英文 UI 字体。

## Colors

当前色板以中性灰和冷静青绿为主：

- 页面背景：`#F6F7F9`
- 内容面板：`#FFFFFF`
- 主文本：`#1F2933`
- 摘要文本：`#394653`
- 元信息：`#65717F`
- 分割线：`#D9DEE5`
- 链接/强调：`#0F766E`
- 标签底色：`#EEF6F4`
- 标签文字：`#0F625B`

青绿色只用于可点击链接、返回按钮、标题 hover 和标签语义，不要扩大成整页品牌渐变。不要引入靛蓝、紫蓝、霓虹蓝作为主视觉。

## Typography

推荐字体栈：

```css
font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
```

当前层级：

- 页面标题：`28px`，字重 `750`
- 区块标题：`18px`，字重 `700`
- 新闻标题：`16px`，字重 `700`
- 正文摘要：`15px`，行高 `1.5`
- 元信息：`13px`
- 标签：`12px`

不要使用过大的标题或品牌口号。这个产品的主角是新闻条目，不是页面自身。

## Layout

内容最大宽度保持 `1120px`，页面左右留白使用 `calc(100vw - 32px)` 的模式。顶部栏使用白底和底部分割线，不做沉重阴影。

新闻列表是一个带边框和圆角的整体容器，每条新闻通过底部分割线分隔。桌面端采用两列结构：左侧标题/摘要/元信息，右侧标签；移动端降级为单列，标签移到正文下方并左对齐。

不要把每条新闻做成独立漂浮卡片，也不要在列表外再套多层卡片。当前连续列表更适合日报阅读和快速扫读。

## Components

### Topbar

顶部只展示日报标题和生成元信息，例如日期、Top 数量、来源数量、生成时间。它应该像报表页头，而不是落地页 hero。允许添加简短导航或返回链接，但不要加入口号、插画或 CTA 按钮。

### News Item

每条新闻的视觉优先级：

1. 标题链接
2. 中文摘要或 excerpt
3. 来源、时间、score、importance
4. 标签

标题 hover 使用 `--accent`。摘要保持正文色，不要过浅。元信息可以换行，但不能挤压标题和摘要。

### Tags

标签使用浅青底和青绿文字，圆角为 pill。每条最多展示 6 个标签是合理上限。标签内容应短，避免长句；如果未来有长标签，优先截断或换行，而不是撑破列表。

### Empty State

空状态应直接说明下一步命令，例如 `uv run ai-news refresh`。保持朴素文字和 inline code 样式，不需要插画。

### Code

命令和文件路径使用 monospace，浅灰底，圆角 `5px`。不要用大块代码卡片替代空状态或说明文案。

## Do's and Don'ts

Do:

- 保持静态 HTML/CSS 简洁，优先修改 `src/ai_news/render.py` 中的模板和 `STYLE_CSS`。
- 保留日期、来源数、生成时间、score、importance 等可信度信息。
- 优化标题、摘要、元信息、标签之间的阅读层级。
- 在移动端确保长标题、中文摘要、URL 来源和标签不会横向溢出。
- 新增视觉 token 或组件模式时，同步更新本文档。

Don't:

- 不要引入 Tailwind、React/Vue、客户端 JS 或远程字体，只为页面视觉做复杂化。
- 不要使用 AI SaaS 常见的紫蓝渐变、发光边框、玻璃拟态、漂浮卡片、装饰光球。
- 不要做营销式 hero 或“AI 新闻助手”品牌大横幅。
- 不要把每条新闻拆成强阴影卡片，列表阅读会变慢。
- 不要隐藏来源、时间、score、importance；这些是聚合排序可信度的一部分。

## AI Usage Protocol

AI 修改这个项目的页面设计时，先读本 `DESIGN.md`，再读 `src/ai_news/render.py`。如果要改生成页面样式，应修改 `STYLE_CSS` 和对应 Jinja2 模板，然后运行：

```bash
uv run ai-news render
```

非平凡视觉改动应打开 `public/index.html` 或本地服务检查桌面和移动端宽度。检查重点：标题是否换行自然、摘要是否易读、标签是否不挤压正文、元信息是否完整、页面是否仍保持静态轻量。

推荐给 AI 的简短设计提示词：

> 按本地 AI 日报阅读页设计：白底连续列表、青绿色轻强调、来源和分数透明、摘要易读、静态轻量、避免紫蓝 AI 模板和营销 hero。
