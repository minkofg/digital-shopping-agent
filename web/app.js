"use strict";

const $ = (id) => document.getElementById(id);
const welcome = $("welcome");
const emptyTrace = $("trace-content").firstElementChild.cloneNode(true);
const selected = new Set();

let token = sessionStorage.getItem("gadget-session") || "";
let busy = false;
let connected = false;
let pendingRefund = null;

const labels = {
  recommend: "推荐商品",
  compare: "对比商品",
  product_detail: "查询详情与库存",
  policy: "查询政策",
  list_orders: "查询订单",
  order_detail: "查询订单详情",
  request_refund: "检查退款资格",
};

const statuses = {
  delivered: "已签收",
  refund_requested: "退款申请中",
  refunded: "已退款",
};

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text, handler, className = "") {
  const node = element("button", className, text);
  node.type = "button";
  node.dataset.operation = "true";
  node.addEventListener("click", handler);
  return node;
}

function money(value) {
  return Number(value).toLocaleString("zh-CN");
}

function setBusy(value) {
  busy = value;
  $("working").hidden = !value;
  $("message").disabled = value || !connected;
  $("send").disabled = value || !connected;
  $("user").disabled = value;
  $("reset").disabled = value || !connected;
  $("retry").disabled = value;
  document
    .querySelectorAll("[data-prompt],[data-operation],#confirm-refund,#cancel-refund,input[type=checkbox]")
    .forEach((node) => {
      node.disabled = value || !connected;
    });
  document.querySelectorAll(".compare-selection").forEach((node) => {
    node.disabled = value || !connected || selected.size < 2 || selected.size > 4;
  });
}

function showError(message, reconnect = false) {
  $("error-text").textContent = message;
  $("error").hidden = false;
  $("retry").hidden = !reconnect;
}

function showConnection(ok) {
  connected = ok;
  $("connection").textContent = ok ? "已连接" : "连接中断";
  $("connection").classList.toggle("offline", !ok);
}

async function api(path, body, authorized = true) {
  const headers = { "Content-Type": "application/json" };
  if (authorized && token) {
    headers.Authorization = `Bearer ${token}`;
  }

  let response;
  try {
    response = await fetch(path, {
      method: body === undefined ? "GET" : "POST",
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("无法连接服务，请检查本地服务是否仍在运行。不会自动重试操作。");
  }

  const data = await response.json();
  if (!response.ok) {
    if (response.status === 401) {
      token = "";
      sessionStorage.removeItem("gadget-session");
      showConnection(false);
    }
    const detail = data.detail;
    const message = typeof detail === "string" ? detail : detail?.reply || "请求未完成，请检查输入后重试。";
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return data;
}

function stockLabel(product) {
  if (product.stock === null || product.stock === undefined) {
    return "库存未知";
  }
  const label = product.stock === 0 ? "暂时缺货" : `有货 · ${product.stock}台`;
  return product.stock_source === "cache" ? `${label}（缓存）` : label;
}

function updateSelection(id, checked) {
  if (checked && !selected.has(id) && selected.size >= 4) {
    document.querySelectorAll("input[data-product-id]").forEach((node) => {
      node.checked = selected.has(node.dataset.productId);
    });
    showError("一次最多对比 4 件商品，请先取消一项。");
    return;
  }

  if (checked) {
    selected.add(id);
  } else {
    selected.delete(id);
  }

  document.querySelectorAll("input[data-product-id]").forEach((node) => {
    node.checked = selected.has(node.dataset.productId);
  });
  document.querySelectorAll(".compare-selection").forEach((node) => {
    node.textContent = `对比已选商品（${selected.size}）`;
  });
  setBusy(busy);
}

function productGrid(products) {
  const wrapper = element("div");
  const grid = element("div", "product-grid");

  products.forEach((product) => {
    const card = element("article", "product");
    const top = element("div", "product-top");
    top.append(element("span", "", product.id));
    top.append(
      element(
        "span",
        `stock${product.stock === null || product.stock === 0 ? " unavailable" : ""}`,
        stockLabel(product)
      )
    );

    const price = element("div", "price", `¥${money(product.price)}`);
    price.append(element("small", "", "元"));
    card.append(top, element("h3", "", product.name), price);

    const specEntries = Object.entries(product.specs || {}).filter(
      ([, value]) => value !== null && value !== undefined
    );
    if (specEntries.length) {
      const summary = specEntries
        .slice(0, 2)
        .map(([, value]) => value)
        .join(" · ");
      card.append(element("p", "product-meta", summary));
    }
    if (product.stock_warning) {
      card.append(element("p", "stock-warning", product.stock_warning));
    }

    const foot = element("div", "product-foot");
    const label = element("label");
    const check = element("input");
    check.type = "checkbox";
    check.dataset.productId = product.id;
    check.checked = selected.has(product.id);
    check.addEventListener("change", () => updateSelection(product.id, check.checked));
    label.append(check, document.createTextNode("加入对比"));

    foot.append(
      label,
      button("查看详情", () => sendMessage(`请查询商品 ${product.id} 的详情和当前库存。`))
    );
    card.append(foot);
    grid.append(card);
  });

  wrapper.append(grid);
  if (products.length) {
    wrapper.append(
      button(
        `对比已选商品（${selected.size}）`,
        () => sendMessage(`请对比这些商品：${Array.from(selected).join("、")}。`),
        "compare-selection"
      )
    );
  }
  return wrapper;
}

function comparison(result) {
  const wrap = element("div", "comparison-wrap");
  const table = element("table", "comparison-table");
  table.append(element("caption", "sr-only", "商品价格、库存与已有参数对比"));

  const head = element("thead");
  const row = element("tr");
  row.append(element("th", "", "对比项"));
  result.products.forEach((product) => row.append(element("th", "", product.name)));
  head.append(row);
  table.append(head);

  const body = element("tbody");
  const fields = [
    ["价格", (p) => `¥${money(p.price)}`],
    ["库存", stockLabel],
    ...result.spec_fields.map((key) => [key, (p) => p.specs[key] ?? "未知"]),
  ];
  fields.forEach(([name, read]) => {
    const line = element("tr");
    line.append(element("td", "", name));
    result.products.forEach((product) => line.append(element("td", "", read(product))));
    body.append(line);
  });

  table.append(body);
  wrap.append(table);
  wrap.append(element("p", "", `价格相差 ¥${money(result.price_difference)}。`));
  result.notes.forEach((note) => wrap.append(element("p", "", note)));
  result.products.forEach((p) => {
    if (p.stock_warning) {
      wrap.append(element("p", "stock-warning", `${p.name}：${p.stock_warning}`));
    }
  });
  return wrap;
}

function renderOrders(orders) {
  const list = element("div");
  if (!orders.length) {
    list.append(element("p", "", "没有找到你的订单。"));
  }
  orders.forEach((order) => {
    const row = element("div", "order-row");
    const text = element("div");
    text.append(element("strong", "", `订单 ${order.id} · ¥${money(order.amount)}`));
    text.append(element("p", "", `${order.product_id} · ${statuses[order.status] || order.status}`));
    row.append(text);
    if (order.status === "delivered") {
      row.append(
        button("申请模拟退款", () => sendMessage(`请为订单 ${order.id} 申请模拟退款。`))
      );
    }
    list.append(row);
  });
  return list;
}

function renderAction(result, parent) {
  if (result.kind === "answer" && Array.isArray(result.recommendations)) {
    parent.append(element("p", "result-heading", `按 ¥${money(result.actual_max_price)} 以内查询`));
    if (result.recommendations.length) {
      parent.append(productGrid(result.recommendations));
    } else {
      parent.append(element("p", "reply-text", "没有符合条件的商品，可以调整预算或品类再找找。"));
    }
  } else if (result.products) {
    parent.append(element("h3", "result-heading", "商品对比"), comparison(result));
  } else if (result.product) {
    parent.append(element("p", "result-heading", "商品详情"), productGrid([result.product]));
    const entries = Object.entries(result.product.specs || {});
    if (entries.length) {
      const list = element("dl", "product-specs");
      entries.forEach(([key, value]) => {
        list.append(element("dt", "", key), element("dd", "", value ?? "未知"));
      });
      parent.append(list);
    } else {
      parent.append(element("p", "", "目前资料未提供硬件参数。"));
    }
  } else if (result.orders || result.order) {
    parent.append(renderOrders(result.orders || [result.order]));
  } else {
    parent.append(element("p", "reply-text", result.reply || "本次请求没有可展示的结果。"));
  }

  (result.citations || []).forEach((citation) => {
    const details = element("details", "citation");
    details.append(
      element("summary", "", `查看依据 · ${citation.source.record_id}`),
      element("blockquote", "", citation.quote),
      element("small", "", `来源：${citation.source.path} · ${citation.source.record_id}`)
    );
    parent.append(details);
  });
}

function renderHistory(history) {
  $("messages").replaceChildren();
  if (!history.length) {
    $("messages").append(welcome);
  }

  history.forEach((event) => {
    const turn = element("article", "turn");
    if (event.type === "chat") {
      turn.append(element("div", "user-message", event.message));
      const heading = element("div", "assistant-heading");
      const mark = element("img");
      mark.src = "/assets/icon.svg";
      mark.alt = "";
      heading.append(mark, document.createTextNode("Gadget Agent"));
      turn.append(heading);

      const content = element("div", "assistant-content");
      if (event.actions?.length) {
        event.actions.forEach((action) => renderAction(action.result, content));
      } else {
        content.append(element("p", "reply-text", event.reply));
      }
      turn.append(content);
    } else {
      turn.append(element("p", "event-message", event.reply));
    }
    $("messages").append(turn);
  });

  renderTrace(history);
}

function renderTrace(history) {
  const actions = history.flatMap((event) => event.actions || []);
  $("trace-count").textContent = actions.length;
  if (!history.length) {
    $("trace-content").replaceChildren(emptyTrace.cloneNode(true));
    return;
  }

  const root = $("trace-content");
  root.replaceChildren();
  const stepNames = {
    validate_budget: "预算核验",
    search_products: "商品搜索",
    check_stock: "库存查询",
    rank_products: "推荐排序",
  };
  const stepStates = {
    passed: "通过",
    executed: "已执行",
    reused: "复用结果",
    degraded: "降级处理",
    failed: "未通过",
  };

  history.forEach((event) => {
    (event.actions || []).forEach((action) => {
      const section = element("section", "trace-step");
      const heading = element("div", "trace-step-heading");
      heading.append(
        element("strong", "", labels[action.name] || action.name),
        element("span", "", `${Math.round(action.duration_ms)} ms`)
      );
      section.append(heading);

      if (action.result.kind === "error" || action.result.kind === "blocked") {
        section.append(element("p", "trace-mode", action.result.reply));
      }
      (action.result.steps || []).forEach((step) => {
        section.append(
          element("p", "", `${stepNames[step.name] || step.name} · ${stepStates[step.status] || step.status}`)
        );
      });
      if (action.result.retrieval_mode) {
        section.append(
          element("p", "", action.result.retrieval_mode === "hybrid" ? "检索：关键词 + 向量" : "检索：关键词降级")
        );
      }
      (action.result.warnings || []).forEach((warning) => {
        section.append(element("p", "trace-mode", warning));
      });

      const details = element("details");
      details.append(
        element("summary", "", "查看输入与结果"),
        element(
          "pre",
          "",
          JSON.stringify({ tool: action.name, input: action.arguments, result: action.result }, null, 2)
        )
      );
      section.append(details);
      root.append(section);
    });

    if (event.type !== "chat") {
      root.append(element("p", "event-message", event.reply));
    }
  });
}

async function refresh() {
  const info = await api("/api/session");
  $("user").value = info.user_id;
  pendingRefund = info.pending_refund;
  $("pending").hidden = !pendingRefund;
  if (pendingRefund) {
    $("pending-description").textContent = `订单 ${pendingRefund.order_id} · 申请金额 ¥${money(pendingRefund.amount)}`;
  }
  renderHistory(info.history);
  showConnection(true);
}

async function connect(force = false) {
  if (busy) return;
  setBusy(true);
  $("error").hidden = true;
  try {
    if (force || !token) {
      const result = await api("/api/sessions", { user_id: $("user").value || "U01" }, false);
      token = result.session_token;
      sessionStorage.setItem("gadget-session", token);
      selected.clear();
    }
    await refresh();
  } catch (error) {
    showConnection(false);
    showError(error.message, true);
  } finally {
    setBusy(false);
  }
}

async function streamChat(message, onEvent) {
  const headers = { "Content-Type": "application/json" };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  let response;
  try {
    response = await fetch("/api/chat/stream", {
      method: "POST",
      headers,
      body: JSON.stringify({ message }),
    });
  } catch {
    throw new Error("无法连接服务，请检查本地服务是否仍在运行。不会自动重试操作。");
  }

  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) {
      token = "";
      sessionStorage.removeItem("gadget-session");
      showConnection(false);
    }
    const detail = data.detail;
    const msg = typeof detail === "string" ? detail : detail?.reply || "请求未完成，请检查输入后重试。";
    const error = new Error(msg);
    error.status = response.status;
    throw error;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let doneEvent = null;

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() || "";

    for (const frame of frames) {
      let eventType = "message";
      const dataLines = [];
      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) {
          eventType = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }
      if (!dataLines.length) continue;
      const payload = JSON.parse(dataLines.join("\n"));
      if (eventType === "error") {
        throw new Error(payload.reply || "流式响应处理失败。");
      }
      if (eventType === "done") {
        doneEvent = payload;
      } else {
        onEvent(eventType, payload);
      }
    }
  }

  if (!doneEvent) {
    throw new Error("连接在回复完成前中断，输入已保留；请先刷新确认上一轮结果。");
  }
  return doneEvent;
}

async function sendMessage(message) {
  if (busy || !connected || !message.trim()) return;
  const text = message.trim();
  if (text.length > 4000) {
    showError("问题超过4000字，请缩短后发送。");
    return;
  }

  setBusy(true);
  $("error").hidden = true;
  $("message").value = "";
  $("working").textContent = "正在理解需求…";
  if ($("welcome")) {
    welcome.remove();
  }

  const temporary = element("div", "turn");
  temporary.append(element("div", "user-message", text));
  const progress = element("ul", "stream-progress");
  temporary.append(progress);
  $("messages").append(temporary);

  try {
    await streamChat(text, (eventType, payload) => {
      if (eventType === "status") {
        $("working").textContent = payload.message || "正在查询，请稍候…";
      } else if (eventType === "tool_start") {
        const label = labels[payload.name] || payload.name;
        $("working").textContent = `正在执行：${label}…`;
      } else if (eventType === "tool_result") {
        const label = labels[payload.name] || payload.name;
        progress.append(element("li", "", `${label}完成（${Math.round(payload.duration_ms)} ms）`));
      }
    });
    await refresh();
  } catch (error) {
    temporary.remove();
    $("message").value = text;
    showError(error.message, !connected);
  } finally {
    $("working").textContent = "正在查询，请稍候…";
    setBusy(false);
    if (connected) {
      $("message").focus({ preventScroll: true });
    }
  }
}

async function refundAction(confirm) {
  if (busy || !pendingRefund) return;
  setBusy(true);
  $("error").hidden = true;
  try {
    await api(`/api/refunds/${confirm ? "confirm" : "cancel"}`, {
      confirmation_id: pendingRefund.confirmation_id,
    });
    await refresh();
  } catch (error) {
    if (connected) {
      try {
        await refresh();
      } catch {}
    }
    showError(error.message, !connected);
  } finally {
    setBusy(false);
  }
}

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  sendMessage($("message").value);
});

$("message").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    sendMessage(event.target.value);
  }
});

document.querySelectorAll("[data-prompt]").forEach((node) => {
  node.addEventListener("click", () => sendMessage(node.dataset.prompt));
});

$("user").addEventListener("change", () => connect(true));
$("retry").addEventListener("click", () => connect(!token));
$("dismiss-error").addEventListener("click", () => {
  $("error").hidden = true;
});
$("confirm-refund").addEventListener("click", () => refundAction(true));
$("cancel-refund").addEventListener("click", () => refundAction(false));

$("reset").addEventListener("click", async () => {
  if (busy || !connected) return;
  setBusy(true);
  try {
    await api("/api/session/reset", {});
    selected.clear();
    await refresh();
  } catch (error) {
    showError(error.message, !connected);
  } finally {
    setBusy(false);
  }
});

async function start() {
  try {
    const data = await api("/api/demo-users", undefined, false);
    const badge = $("offline-demo-badge");
    badge.hidden = !["offline", "live-demo"].includes(data.demo_mode);
    if (data.demo_mode === "live-demo") {
      badge.textContent = "联网演示";
      badge.title = "真实模型 · 固定模拟日期 · 模拟数据";
    }
    $("user").replaceChildren(
      ...data.users.map((user) => {
        const option = element("option", "", `${user.name} · ${user.id}`);
        option.value = user.id;
        return option;
      })
    );
    if (matchMedia("(max-width: 900px)").matches) {
      $("trace-disclosure").open = false;
    }
    await connect();
  } catch (error) {
    showConnection(false);
    showError(error.message, true);
    setBusy(false);
  }
}

start();
