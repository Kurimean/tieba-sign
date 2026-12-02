#!/usr/bin/env python3
"""百度贴吧自动签到 —— GitHub Actions 版（纯标准库）

API 参考：Unprincess17/tieba（TypeScript 版）的实现，
但用 Python 标准库重写，不需要 pip install。

关键设计：
  - BDUSS 每次请求都通过 Cookie 头显式传递（不依赖 CookieJar 状态）
  - 用 mo/q/sync 验证登录态（dc/common/tbs 对无效凭证也会返回 tbs，不可信）
  - 通过 newmoindex 的 is_sign 字段跳过已签到的吧，减少请求
  - 日志只输出统计，不输出吧名（公开仓库日志可被任何人看到）
"""
import json
import os
import random
import sys
import time
import urllib.parse
import urllib.request

BDUSS = os.environ.get("BDUSS", "").strip()

MIN_DELAY = 1.0
MAX_DELAY = 2.5
RETRY = 3
TIMEOUT = 15

UA_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
UA_MOBILE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 Safari/604.1"
)


def request(url, *, data=None, ua=UA_DESKTOP, referer="https://tieba.baidu.com/",
            extra=None, timeout=TIMEOUT):
    """发请求；BDUSS 每次都显式写进 Cookie 头。"""
    req = urllib.request.Request(url, data=data)
    req.add_header("User-Agent", ua)
    req.add_header("Cookie", f"BDUSS={BDUSS}")
    req.add_header("Accept", "application/json, text/javascript, */*; q=0.01")
    req.add_header("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.8")
    req.add_header("Referer", referer)
    if extra:
        for k, v in extra.items():
            req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def verify_login():
    """用 mo/q/sync 验证 BDUSS，返回 (是否有效, 错误信息)。"""
    raw = request(
        "https://tieba.baidu.com/mo/q/sync",
        ua=UA_MOBILE,
        referer="https://tieba.baidu.com/home/main",
    )
    j = json.loads(raw)
    ok = j.get("no") == 0 and j.get("error") == "success"
    return ok, "" if ok else (j.get("error_msg") or j.get("error") or "未知错误")


def get_tbs():
    raw = request("https://tieba.baidu.com/dc/common/tbs", ua=UA_MOBILE,
                  referer="https://tieba.baidu.com/")
    j = json.loads(raw)
    return j.get("tbs", ""), j.get("is_login")


def get_forum_list():
    """返回 (待签到贴吧列表, 已签到数量)。"""
    raw = request(
        "https://tieba.baidu.com/mo/q/newmoindex",
        ua=UA_MOBILE,
        referer="https://tieba.baidu.com/index/tbwise/forum",
        extra={"Content-Type": "application/octet-stream"},
    )
    j = json.loads(raw)
    if j.get("error") != "success":
        raise RuntimeError(f"获取贴吧列表失败: {j.get('error_msg') or j.get('error')}")

    data = j.get("data") or {}
    items = data.get("like_forum") or []
    todo, already = [], 0
    for it in items:
        name = it.get("forum_name")
        if not name:
            continue
        # is_sign: 1=今日已签，0=未签
        if it.get("is_sign") in (1, "1", True):
            already += 1
        else:
            todo.append(name)

    # 去重保序
    seen, ordered = set(), []
    for n in todo:
        if n not in seen:
            seen.add(n)
            ordered.append(n)
    return ordered, already


def sign_one(tbs, forum):
    body = urllib.parse.urlencode(
        {"ie": "utf-8", "kw": forum, "tbs": tbs}
    ).encode("utf-8")

    for _ in range(RETRY):
        try:
            raw = request(
                "https://tieba.baidu.com/sign/add",
                data=body,
                ua=UA_DESKTOP,
                referer="https://tieba.baidu.com/",
                extra={
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    "X-Requested-With": "XMLHttpRequest",
                },
                timeout=12,
            )
            j = json.loads(raw)
            code = j.get("no")
            msg = str(j.get("error") or "").lower()
            if code == 0:
                return "ok"
            if "already" in msg or "已签" in msg or code == 1101:
                return "already"
            if code in (1102, 340006):
                return "skip"
        except Exception:
            pass
        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    return "fail"


def mask(s):
    return f"{s[:4]}...{s[-4:]}" if len(s) > 10 else "***" if s else "(空)"


def main():
    if not BDUSS:
        print("错误: 未设置 BDUSS 环境变量", file=sys.stderr, flush=True)
        return 1

    print(f"BDUSS: {mask(BDUSS)}（长度 {len(BDUSS)}）", flush=True)

    # 1. 验证登录
    for attempt in range(RETRY):
        try:
            ok, err = verify_login()
            if ok:
                break
        except Exception as e:
            err = str(e)
        if attempt < RETRY - 1:
            time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    else:
        print(f"错误: BDUSS 无效或已过期（{err}），请重新获取后更新 Secret",
              file=sys.stderr, flush=True)
        return 1
    print("登录态: 有效（mo/q/sync 验证通过）", flush=True)

    # 2. 取 tbs
    try:
        tbs, _ = get_tbs()
    except Exception as e:
        print(f"错误: 获取 tbs 失败: {e}", file=sys.stderr, flush=True)
        return 1
    if not tbs:
        print("错误: tbs 为空，百度接口异常", file=sys.stderr, flush=True)
        return 1
    print(f"tbs: 已获取", flush=True)

    # 3. 拉贴吧列表
    for attempt in range(RETRY):
        try:
            forums, already = get_forum_list()
            break
        except Exception as e:
            err = str(e)
            if attempt < RETRY - 1:
                time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    else:
        print(f"错误: 拉取贴吧列表失败（{err}）", file=sys.stderr, flush=True)
        return 1

    print(f"关注贴吧: 待签 {len(forums)} 个，已签 {already} 个\n", flush=True)

    stats = {"ok": 0, "already": 0, "skip": 0, "fail": 0}
    for idx, forum in enumerate(forums, 1):
        status = sign_one(tbs, forum)
        # 防御：未知状态也归入 fail，避免 KeyError
        stats[status if status in stats else "fail"] += 1
        print(f"  [{idx}/{len(forums)}] {status}", flush=True)
        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

    print("\n" + "=" * 40, flush=True)
    print("签到汇总", flush=True)
    print("=" * 40, flush=True)
    print(f"  成功:     {stats['ok']}", flush=True)
    print(f"  已签过:   {stats['already'] + already}", flush=True)
    print(f"  跳过:     {stats['skip']}", flush=True)
    print(f"  失败:     {stats['fail']}", flush=True)
    print(f"  总计:     {len(forums) + already}", flush=True)

    # 全部失败才算异常，避免个别网络波动让 Actions 天天报红
    if stats["fail"] == len(forums) and len(forums) > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
