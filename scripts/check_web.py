"""真实浏览器验收。使用已安装Playwright和Chrome的Python运行，需要模型密钥。"""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]


def main():
    artifacts = ROOT / ".artifacts"
    artifacts.mkdir(exist_ok=True)
    db_file = artifacts / "check_web.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(db_file) + suffix)
        if candidate.exists():
            candidate.unlink()
    env = {**os.environ, "APP_DB_PATH": str(db_file)}
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-B", "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "error"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = monotonic() + 15
        while True:
            if process.poll() is not None:
                raise RuntimeError("服务启动失败：" + process.stderr.read().decode(errors="replace"))
            try:
                with urlopen(base_url + "/health", timeout=1):
                    break
            except (URLError, OSError):
                if monotonic() > deadline:
                    raise RuntimeError("服务启动超时")
                sleep(.1)
        with sync_playwright() as playwright:
            executable = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
            launch_options = {"executable_path": executable} if executable else {"channel": "chrome"}
            browser = playwright.chromium.launch(**launch_options, headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 960}, device_scale_factor=1)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(base_url)
            page.locator("#connection").filter(has_text="已连接").wait_for(timeout=20000)
            page.screenshot(path=str(artifacts / "web-desktop-empty.png"), full_page=True, animations="disabled")

            def idle():
                page.locator("#message:not([disabled])").wait_for(timeout=120000)
                assert page.locator("#error").is_hidden(), page.locator("#error-text").inner_text()

            def send(message):
                page.locator("#message").fill(message)
                page.locator("#message").press("Enter")
                idle()

            page.locator(".suggestions button").first.click()
            idle()
            assert page.locator(".product h3").first.inner_text() == "Redmi Note 13"
            assert "暂时缺货" in page.locator(".product").first.inner_text()
            assert page.locator(".trace-step").count() >= 1
            send("手机保修多久？退货运费谁付？两个问题都回答。")
            assert page.locator(".citation").count() >= 1
            assert "资料不足" in page.locator("#messages").inner_text()
            page.locator(".citation summary").first.click()
            assert "整机保修1年" in page.locator(".citation blockquote").first.inner_text()
            page.screenshot(path=str(artifacts / "web-desktop-results.png"), full_page=True, animations="disabled")
            page.reload()
            idle()
            assert page.locator(".product h3").count() >= 1
            page.get_by_role("button", name="我的订单", exact=True).click()
            idle()
            page.get_by_role("button", name="申请模拟退款", exact=True).first.click()
            idle()
            assert page.locator("#pending").is_visible()
            assert "2,999" in page.locator("#pending-description").inner_text()
            page.locator("#cancel-refund").click()
            idle()
            assert page.locator("#pending").is_hidden()
            send("请为订单O01申请模拟退款。")
            assert page.locator("#pending").is_visible()
            page.screenshot(path=str(artifacts / "web-refund-confirmation.png"), full_page=True, animations="disabled")
            page.locator("#confirm-refund").click()
            idle()
            assert page.locator("#pending").is_hidden()
            assert "模拟退款申请已受理" in page.locator("#messages").inner_text()
            page.locator("#reset").click()
            idle()
            assert page.locator("#welcome").is_visible()
            assert "等待第一次提问" in page.locator("#trace-content").inner_text()
            page.locator("#user").select_option("U02")
            idle()
            assert page.locator(".turn").count() == 0
            send("把我的预算改成3000元，搜索手机。")
            assert page.locator("input[data-product-id]").count() == 2
            page.locator("input[data-product-id]").nth(0).check()
            page.locator("input[data-product-id]").nth(1).check()
            page.get_by_role("button", name="对比已选商品（2）", exact=True).first.click()
            idle()
            assert page.locator(".comparison-table").count() == 1
            assert "Reno 11" in page.locator(".comparison-table").inner_text()
            assert "Redmi Note 13" in page.locator(".comparison-table").inner_text()
            page.screenshot(path=str(artifacts / "web-comparison.png"), full_page=True, animations="disabled")
            page.locator("#reset").click()
            idle()
            page.set_viewport_size({"width": 390, "height": 844})
            page.locator("#trace-disclosure").evaluate("node => node.open = false")
            page.screenshot(path=str(artifacts / "web-mobile-empty.png"), full_page=True, animations="disabled")
            send("预算1500元，帮我找手机。")
            assert page.locator(".product h3").first.inner_text() == "Redmi Note 13"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(artifacts / "web-mobile-results.png"), full_page=True, animations="disabled")
            page.route("**/api/chat/stream", lambda route: route.abort())
            page.locator("#message").fill("这次请求测试连接失败")
            page.locator("#message").press("Enter")
            page.locator("#message:not([disabled])").wait_for(timeout=10000)
            page.locator("#error").wait_for(state="visible", timeout=10000)
            assert page.locator("#message").input_value() == "这次请求测试连接失败"
            page.unroute("**/api/chat/stream")
            page.route("**/api/chat/stream", lambda route: route.fulfill(
                status=200, content_type="text/event-stream",
                body='event: status\ndata: {"stage":"thinking"}\n\n',
            ))
            page.locator("#message").fill("中途断流测试")
            page.locator("#message").press("Enter")
            page.get_by_text("连接在回复完成前中断", exact=False).wait_for(timeout=10000)
            assert page.locator("#message").input_value() == "中途断流测试"
            page.unroute("**/api/chat/stream")
            scenarios = ["推荐", "引用与资料不足", "刷新恢复", "订单查询", "退款取消", "退款确认",
                         "重置", "切换用户", "商品勾选与对比", "手机布局", "网络错误与输入保留", "中途断流与输入保留"]
            if env.get("GADGET_OFFLINE_DEMO") == "1":
                assert page.locator("#offline-demo-badge").inner_text() == "离线演示"
                send("找4500元以内的笔记本")
                products = page.locator(".product h3").all_text_contents()
                assert "RedmiBook 14 2024" in products
                page.locator("#reset").click()
                idle()
                send("预算6000元，帮我找手机。")
                boxes = page.locator("input[data-product-id]").all()
                assert len(boxes) == 5
                for box in boxes:
                    box.click()
                assert sum(box.is_checked() for box in boxes) == 4
                page.get_by_text("一次最多对比 4 件商品", exact=False).wait_for(timeout=10000)
                scenarios += ["本轮预算上限", "第五件对比拦截"]
            assert not errors, errors
            print(json.dumps({"browser": "passed", "scenarios": scenarios, "page_errors": errors,
                              "screenshots": str(artifacts)}, ensure_ascii=False))
            browser.close()
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stderr.close()


if __name__ == "__main__":
    main()
