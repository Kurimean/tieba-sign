#!/usr/bin/env python3
"""百度贴吧自动签到 —— GitHub Actions 版（纯标准库）

幂等设计：每次运行都先拉关注列表，跳过 is_sign=1 的吧；
即使 is_sign 不准，签到接口对已签到的吧会返回 1101，同样视为成功。
因此一天多次运行是安全的，这也是 workflow 布 6 个 cron 时间点的前提。

隐私：默认日志只输出统计数字，不输出吧名。
需要排查某个失败项时，临时把 Secret DEBUG 设为 true，会打印失败吧名。
"""
import json
import os
import random
import sys
import time
import urllib.parse
import urllib.request

BDUSS = os.environ.get("BDUSS", "").strip()
DEBUG = os.environ.get("DEBUG", "").lower() in ("1", "true", "yes")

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


def log(*args):
    print(*args, flush=True)


def request(url, *, data=None, ua=UA_DESKTOP, referer="https://tieba.baidu.com/",
            extra=None, timeout=TIMEOUT):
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
    """mo/q/sync 是可靠的登录校验；dc/common/tbs 对无效凭证也返回 tbs。"""
    raw = request(
        "https://tieba.baidu.com/mo/q/sync",
        ua=UA_MOBILE,
        referer="https://tieba.baidu.com/home/main",
    )
    j = json.loads(raw)
    ok = j.get("no") == 0 and j.get("error") == "success"
    return ok, "" if ok else (j.get("error_msg") or j.get("error") or "未知错误")


def get_tbs():
    raw = request("https://tieba.baidu.com/dc/common/tbs", ua=UA_MOBILE)
    j = json.loads(raw)
    return j.get("tbs", "")


def get_forum_list():
    """返回 (待签贴吧, 列表里已签数量)。"""
    raw = request(
        "https://tieba.baidu.com/mo/q/newmoindex",
        ua=UA_MOBILE,
        referer="https://tieba.baidu.com/index/tbwise/forum",
        extra={"Content-Type": "application/octet-stream"},
    )
    j = json.loads(raw)
    if j.get("error") != "success":
        raise RuntimeError(f"接口返回 {j.get('error')}: {j.get('error_msg') or ''}")

    items = (j.get("data") or {}).get("like_forum") or []
    todo, already = [], 0
    for it in items:
        name = it.get("forum_name")
        if not name:
            continue
        if it.get("is_sign") in (1, "1", True):
            already += 1
        else:
            todo.append(name)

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
    last = ""
    for _ in range(RETRY):
        try:
            raw = request(
                "https://tieba.baidu.com/sign/add",
                data=body,
                ua=UA_DESKTOP,
                extra={
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    "X-Requested-With": "XMLHttpRequest",
                },
                timeout=12,
            )
            j = json.loads(raw)
            code = j.get("no")
            msg = str(j.get("error") or "")
            last = f"no={code} error={msg}"
            if code == 0:
                return "ok", ""
            # 1101 / 含"已签" = 今天已经签过，视为成功
            if code == 1101 or "已签" in msg or "already" in msg.lower():
                return "already", ""
            # 权限类问题：重试无意义
            if code in (1102, 340006):
                return "skip", last
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    return "fail", last


def mask(s):
    return f"{s[:4]}...{s[-4:]}" if len(s) > 10 else "***" if s else "(空)"


def main():
    if not BDUSS:
        print("错误: 未设置 BDUSS 环境变量", file=sys.stderr, flush=True)
        return 1

    log(f"BDUSS: {mask(BDUSS)}（长度 {len(BDUSS)}）")
    if DEBUG:
        log("DEBUG 模式已开启：失败项会打印吧名")

    # 登录校验（带重试，应对网络抖动）
    err = ""
    for attempt in range(RETRY):
        try:
            ok, err = verify_login()
            if ok:
                break
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        if attempt < RETRY - 1:
            time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    else:
        print(f"错误: BDUSS 无效或已过期（{err}），请重新获取后更新 Secret",
              file=sys.stderr, flush=True)
        return 1
    log("登录态: 有效")

    try:
        tbs = get_tbs()
    except Exception as e:
        print(f"错误: 获取 tbs 失败: {e}", file=sys.stderr, flush=True)
        return 1
    if not tbs:
        print("错误: tbs 为空", file=sys.stderr, flush=True)
        return 1

    err = ""
    for attempt in range(RETRY):
        try:
            forums, already = get_forum_list()
            break
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            if attempt < RETRY - 1:
                time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    else:
        print(f"错误: 拉取贴吧列表失败（{err}）", file=sys.stderr, flush=True)
        return 1

    log(f"贴吧总数: {len(forums) + already}（待签 {len(forums)}，列表已签 {already}）\n")

    stats = {"ok": 0, "already": 0, "skip": 0, "fail": 0}
    problems = []

    for idx, forum in enumerate(forums, 1):
        status, detail = sign_one(tbs, forum)
        stats[status if status in stats else "fail"] += 1
        if status in ("fail", "skip"):
            problems.append((forum, status, detail))
        log(f"  [{idx}/{len(forums)}] {status}")
        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

    log("\n" + "=" * 40)
    log("签到汇总")
    log("=" * 40)
    log(f"  新签成功: {stats['ok']}")
    log(f"  已签过:   {stats['already'] + already}")
    log(f"  跳过:     {stats['skip']}")
    log(f"  失败:     {stats['fail']}")
    log(f"  总计:     {len(forums) + already}")

    if problems:
        log(f"\n有 {len(problems)} 项未成功：")
        if DEBUG:
            for name, status, detail in problems:
                log(f"  [{status}] {name}  {detail}")
        else:
            log("  （设置 Secret DEBUG=true 可查看具体吧名和错误）")

    # 只有"待签数量 >= 2 且全部失败"才报红。
    # 单个固定失败的吧（权限/已解散等）不应让每天每次运行都显示红色，
    # 否则通知疲劳，反而看不到真正的 BDUSS 失效。
    if len(forums) >= 2 and stats["fail"] == len(forums):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
