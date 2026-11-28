"""
主流程编排：process_account（单账号完整流程）、main（多账号循环 + 结果汇总）
"""

import time
import random

from .log import logger, LogTag, LogIcon, LogIndent
from .accounts import get_accounts, get_cookie_from_local, save_cookie_to_local
from .browser import BingRewardsBrowser


# ===========================
# 主流程
# ===========================
def process_account(browser, account):
    """恢复单账号会话，执行任务，并及时持久化更新后的凭证。"""
    idx = account["index"]
    username = account["username"]
    cookie_key = account["cookie_key"]
    token_key = f"{cookie_key}_token"

    logger.info(f"{'='*50}")
    logger.info(f"{LogIcon.START} {LogTag.ACCOUNT} 开始处理账号 {idx}: {username[:3]}***{username[-10:]}")
    logger.info(f"{'='*50}")

    saved_cookie = get_cookie_from_local(cookie_key)
    if not browser.login_with_cookie(saved_cookie, idx):
        logger.info(f"{LogTag.LOGIN} 会话恢复未成功，尝试密码登录")
        if not browser.login(username, account["password"], idx):
            logger.error(f"{LogIcon.FAIL} {LogTag.LOGIN} 账号 {idx} 登录失败")
            logger.info(f"{LogTag.LOGIN} 如需验证码或批准，请运行 python -m bing_rewards.debug_login {idx} --manual")
            return None

    # 验证成功后立即保存，后续任务中断也能保留登录会话。
    new_cookie = browser._get_cookie_string()
    if new_cookie:
        save_cookie_to_local(cookie_key, new_cookie)

    try:
        result = browser.get_rewards_points(idx) or {}
        saved_token = get_cookie_from_local(token_key)
        token_data = browser.get_access_token(saved_token) if saved_token else None
        if not token_data or not token_data.get("access_token"):
            token_data = browser.get_refresh_token(idx)
        if token_data and token_data.get("access_token"):
            saved_token = token_data.get("refresh_token") or saved_token
            if saved_token:
                save_cookie_to_local(token_key, saved_token)
                result["app_sign_in"] = browser.complete_app_sign_in_task(saved_token, idx)
                saved_token = get_cookie_from_local(token_key) or saved_token
                result["read_progress"] = browser.complete_read_tasks(saved_token, idx)
                result["refresh_token"] = get_cookie_from_local(token_key) or saved_token

        result["search_done"] = browser.complete_search_tasks(idx)
        result["visual_search_done"] = browser.complete_visual_search_task(idx)
        browser.complete_dashboard_tasks(idx)
        browser.complete_earn_page_tasks(idx)
        result["claimed_points"] = browser.claim_dashboard_rewards(idx) or 0
        latest_points = browser.get_rewards_points(idx, silent=True)
        if latest_points:
            result.update(latest_points)
        return result
    finally:
        latest_cookie = browser._get_cookie_string()
        if latest_cookie:
            save_cookie_to_local(cookie_key, latest_cookie)


def main():
    accounts = get_accounts()
    if not accounts:
        logger.error(f"{LogIcon.FAIL} {LogTag.SYSTEM} 未检测到有效的本地账号配置!")
        logger.info(f"{LogIcon.INFO} {LogTag.SYSTEM} 请在脚本同目录下创建 bing_accounts.json 文件")
        return

    logger.info(f"{LogIcon.START} {LogTag.SYSTEM} 检测到 {len(accounts)} 个账号")

    results = []

    for account in accounts:
        browser = None
        try:
            browser = BingRewardsBrowser(account_key=account["cookie_key"])
            result = process_account(browser, account)
            results.append({
                "index": account["index"],
                "username": account["username"],
                "result": result,
            })

            # 多账号之间等待
            if account != accounts[-1]:
                wait_time = random.uniform(5, 10)
                logger.info(f"{LogTag.SYSTEM} 账号切换，等待 {wait_time:.1f}s...")
                time.sleep(wait_time)
        except Exception as e:
            logger.error(f"{LogIcon.FAIL} {LogTag.ACCOUNT} 账号 {account['index']} 执行中断: {type(e).__name__}: {e}")
            results.append({"index": account["index"], "username": account["username"], "result": None})
        finally:
            if browser:
                browser.cleanup()

    # 所有账号循环完毕，打印最终总结
    try:
        logger.info(f"\n{'='*50}")
        logger.info(f"{LogIcon.DATA} {LogTag.POINTS} 任务总结")
        logger.info(f"{'='*50}")
        for r in results:
            idx = r["index"]
            uname = r["username"][:3] + "***" + r["username"][-10:]
            if r["result"]:
                pts = r["result"].get("points", "?")
                lvl = r["result"].get("level", "")
                today = r["result"].get("today_points", "?")
                search = r["result"].get("search", {})
                remaining = search.get("remaining", "?")
                s_progress = search.get("progress", "?")
                s_max = search.get("max", "?")
                quests = r["result"].get("quests", {})
                acts = r["result"].get("activities", {})
                reads = r["result"].get("read_progress", 0)
                app_sign = r["result"].get("app_sign_in", -1)
                search_done = r["result"].get("search_done", 0)
                # logger.info(f"[Search] search_done={search_done}")

                app_sign_str = "今日已签到" if app_sign == 0 else (f"已完成({app_sign})" if app_sign > 0 else "失败")
                claimed = r["result"].get("claimed_points", 0)
                claim_str = f"已领取({claimed}分)" if claimed > 0 else "当前无"

                level_str = f" | {lvl}" if lvl else ""
                logger.success(f"✅ 账号{idx} ({r['username']}): {pts} 积分{level_str}")
                logger.info(f"{LogIndent.L2}├── 📊 今日积分: {today}分")
                logger.info(f"{LogIndent.L2}├── 🎁 积分领取: {claim_str}")
                logger.info(f"{LogIndent.L2}├── 📱 APP签到: {app_sign_str}")
                logger.info(f"{LogIndent.L2}├── 📖 APP阅读: {reads} 积分")
                logger.info(f"{LogIndent.L2}├── 🔍 搜索进度: {s_progress}/{s_max} (剩余{remaining}次)")
                vs_done = r["result"].get("visual_search_done", False)
                vs_str = "已完成" if vs_done else "已跳过/无任务"
                logger.info(f"{LogIndent.L2}├── 📸 视觉搜索: {vs_str}")
                logger.info(f"{LogIndent.L2}├── 📋 打卡任务: {quests.get('earned','?')}/{quests.get('total','?')} 分 ({quests.get('progress','?')}/{quests.get('max','?')})")
                logger.info(f"{LogIndent.L2}└── 🎯 继续赚取: {acts.get('earned','?')}/{acts.get('total','?')} ({acts.get('completed','?')}/{acts.get('all','?')})")
            else:
                logger.error(f"{LogIcon.FAIL} 账号{idx} ({uname}): 登录或任务执行失败")

    except Exception as e:
        logger.error(f"{LogIcon.FAIL} {LogTag.SYSTEM} 脚本汇总阶段异常: {e}")
