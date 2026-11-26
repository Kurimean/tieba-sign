# 百度贴吧自动签到

每天自动签到所有已关注的贴吧，通过 GitHub Actions 运行，不需要服务器。

## 用前须知

- 仓库需要是 **Public**，因为 Public 仓库的 Actions 分钟数无限，私有仓库每月只有 2000 分钟
- 仓库公开 **不等于** 账号泄露：BDUSS 存在 Repository Secrets 里，加密保存，别人看不到
- 日志只打印统计数字，不打印你关注了哪些吧

## 部署步骤

### 1. 获取 BDUSS

1. 浏览器登录 [百度贴吧](https://tieba.baidu.com)
2. 按 `F12` 打开开发者工具
3. 切到 **Application**（Chrome）或 **存储**（Firefox）标签
4. 左侧 **Cookies** → 点 `https://tieba.baidu.com`
5. 找到名为 `BDUSS` 的行，复制 **Value** 列的完整内容

> BDUSS 相当于你的登录凭证，有效期通常几个月到一年。**不要发给任何人，也不要贴到聊天工具里。**

### 2. 建仓库并上传文件

在你自己的 GitHub 账号下新建一个 **Public** 仓库，把这两个文件放进去：

```
sign.py
.github/workflows/tieba.yml
```

可以直接在网页上创建文件（点 `Add file` → `Create new file`，路径里带 `/` 会自动建目录）。

### 3. 添加 Secret

仓库页面 → **Settings** → 左侧 **Secrets and variables** → **Actions** → **New repository secret**

- Name: `BDUSS`
- Secret: 粘贴你复制的 BDUSS 值

### 4. 手动跑一次验证

仓库页面 → **Actions** 标签 → 左侧选 **Tieba Auto Sign** → 右侧 **Run workflow** → 绿色按钮

等半分钟，点进这次运行看日志。正常的话会看到：

```
BDUSS: xxxx...xxxx（长度 192）
登录态: 有效
关注贴吧: 42 个，开始签到

  [1/42] ok
  [2/42] ok
  ...

========================================
签到汇总
========================================
  成功:     40
  已签过:   2
  跳过:     0
  失败:     0
  总计:     42
```

### 5. 之后就是自动的

每天的 UTC 00:05（北京时间 08:05）自动跑一次。什么都不用管。

## 常见问题

**BDUSS 失效了会怎样**

脚本会输出 `错误: BDUSS 已失效（拿不到 tbs）`，这次运行标红。你看到红色就重新获取一次 BDUSS，更新 Secret 即可。

Secret 更新方法：Settings → Secrets → Actions → 点 `BDUSS` → Update。

**为什么失败数不为 0 也算成功**

因为有几十个吧，偶尔有一两个因为网络波动失败是正常的。如果全挂，脚本会返回非零退出码，运行会标红。

**想改签到时间**

编辑 `.github/workflows/tieba.yml` 里的 cron 表达式。注意 **cron 用的是 UTC 时间**，北京时间要减 8 小时：

| 北京时间 | UTC cron |
|---|---|
| 08:05 | `5 0 * * *` |
| 20:05 | `5 12 * * *` |
| 每天两次 | `5 0,12 * * *` |

**GitHub 的定时任务会延迟吗**

会，**可能延迟几分钟到几十分钟**，高峰期更明显。这是 GitHub 免费服务的特性，不影响签到（签到只要求当天完成）。

**可以多个账号吗**

可以。在 Secrets 里存 `BDUSS_1`、`BDUSS_2`，然后 workflow 里多跑几个步骤，或者在脚本里改成循环。需要的话告诉我。

## 这脚本做了什么

```
1. 用 BDUSS 换取 tbs（防 CSRF token）
2. 拉取你的关注贴吧列表（分页）
3. 逐个签到，每个之间随机间隔 1.2-3 秒，失败重试 3 次
4. 汇总统计
```

只用了 Python 标准库，不需要 `pip install`，Actions 里跑十几秒就完成。

## 安全提醒

- 仓库设成 Public 后，**任何人都能看到 `sign.py` 和 workflow 文件**——这两个文件里没有凭据，安全
- **BDUSS 只在 Secret 里**，公开仓库的 Secret 别人读不到
- 如果你哪天不想用了，把仓库删掉或者禁用 workflow 即可，BDUSS 不会残留
