#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A股涨幅排行榜爬取工具 - Web服务
基于Python内置http.server，无需额外依赖
"""

import json
import os
import re
import time
import socket
import threading
import traceback
from datetime import datetime, date
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

# 尝试导入 requests，如果没有则使用 urllib
try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    import urllib.request
    HAS_REQUESTS = False

# ─── 强制使用IPv4（解决push2.eastmoney.com IPv6连接问题）───
_orig_getaddrinfo = socket.getaddrinfo
def _ipv4_getaddrinfo(*args, **kwargs):
    results = _orig_getaddrinfo(*args, **kwargs)
    ipv4 = [r for r in results if r[0] == socket.AF_INET]
    return ipv4 if ipv4 else results
socket.getaddrinfo = _ipv4_getaddrinfo

OUTPUT_DIR = "/Users/yangsq410/Desktop/BlistData"

# ─── 2026年中国法定节假日（需每年更新） ──────────────────
HOLIDAYS_2026 = {
    # 元旦
    "2026-01-01", "2026-01-02", "2026-01-03",
    # 春节
    "2026-02-14", "2026-02-15", "2026-02-16", "2026-02-17",
    "2026-02-18", "2026-02-19", "2026-02-20",
    # 清明节
    "2026-04-04", "2026-04-05", "2026-04-06",
    # 劳动节
    "2026-05-01", "2026-05-02", "2026-05-03", "2026-05-04", "2026-05-05",
    # 端午节
    "2026-06-19", "2026-06-20", "2026-06-21",
    # 中秋节
    "2026-09-25", "2026-09-26", "2026-09-27",
    # 国庆节
    "2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04",
    "2026-10-05", "2026-10-06", "2026-10-07",
}

# 调度日志（最近20条）
scheduler_logs = []
# 定时任务：涨幅排行
SCHEDULER_SCHEDULE = [("11:32", "11:37", "mor"), ("15:03", "15:08", "aft")]


def _request_with_retry(url, headers, max_retries=3, delay=2):
    """带重试的HTTP请求（应对服务器间歇性断连）"""
    last_err = None
    for attempt in range(max_retries):
        try:
            # 添加随机延时，避免请求过于频繁
            if attempt > 0:
                time.sleep(delay + attempt)
            
            if HAS_REQUESTS:
                # 使用 requests 库，支持 keep-alive 和更好的连接管理
                session = requests.Session()
                # 禁用 SSL 验证以解决 LibreSSL 兼容性问题
                resp = session.get(url, headers=headers, timeout=30, verify=False)
                resp.raise_for_status()
                return resp.text
            else:
                # 回退到 urllib
                import ssl
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
                    return resp.read().decode("utf-8")
        except Exception as e:
            last_err = e
            if attempt < max_retries - 1:
                time.sleep(delay)
    raise last_err


# ─── 爬虫逻辑 ───────────────────────────────────────────

# 新浪财经请求头
_SINA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://vip.stock.finance.sina.com.cn/mkt/",
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
}


def fetch_sina_page(page_num, page_size=100, sort_by="changepercent"):
    """从新浪财经获取排行数据
    sort_by: changepercent(涨幅), turnoverratio(换手率), amount(成交额)
    """
    url = (
        f"https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        f"Market_Center.getHQNodeData?page={page_num}&num={page_size}"
        f"&node=hs_a&sort={sort_by}&asc=0"
    )
    raw = _request_with_retry(url, _SINA_HEADERS, max_retries=3, delay=1)
    
    # 新浪财经返回的是JSON数组
    data = json.loads(raw)
    if not data or len(data) == 0:
        raise ValueError("API返回数据为空，可能非交易时间")
    return data


def fetch_stock_data(total=300, sort_by="changepercent"):
    """从新浪财经获取排行数据"""
    all_stocks = []
    page_size = 100
    pages_needed = (total + page_size - 1) // page_size
    for page in range(1, pages_needed + 1):
        stocks = fetch_sina_page(page, page_size, sort_by)
        all_stocks.extend(stocks)
        if len(stocks) < page_size:
            break
    return all_stocks[:total]


def fmt(val):
    if val == "-" or val is None or val == "":
        return "-"
    return str(val)


def save_to_markdown(stocks, rank_type="涨幅"):
    """保存新浪财经数据到Markdown"""
    now = datetime.now()
    today = now.strftime("%Y%m%d")
    
    # 根据排行类型确定文件名后缀
    type_map = {"涨幅": "change", "换手率": "tor", "成交额": "amount"}
    type_suffix = type_map.get(rank_type, "change")
    suffix = f"{type_suffix}_mor" if now.hour < 15 else f"{type_suffix}_aft"
    filename = f"{today}_list_{suffix}.md"
    filepath = os.path.join(OUTPUT_DIR, filename)

    lines = [
        f"# A股{rank_type}排行榜 Top 300 ({today})",
        "",
        "| 排名 | 股票代码 | 名称 | 现价 | 涨幅(%) | 涨跌额 | 成交量(手) | 成交额 | 换手率(%) |",
        "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for i, s in enumerate(stocks, 1):
        # 新浪财经字段映射
        code = s.get("code", "-")
        name = s.get("name", "-")
        trade = s.get("trade", "-")
        changepercent = s.get("changepercent", "-")
        pricechange = s.get("pricechange", "-")
        volume = s.get("volume", "-")
        amount = s.get("amount", "-")
        turnoverratio = s.get("turnoverratio", "-")
        
        lines.append(
            f"| {i} | {code} | {name} | {trade} | {changepercent} | {pricechange} | {volume} | {amount} | {turnoverratio} |"
        )
    lines.append("")
    lines.append(f"> 数据来源：新浪财经 | 爬取时间：{now.strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("")

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    return filename, filepath


def build_table_rows(stocks):
    """构建新浪财经数据的前端表格行"""
    rows = []
    for i, s in enumerate(stocks, 1):
        rows.append({
            "rank": i,
            "code": s.get("code", "-"),
            "name": s.get("name", "-"),
            "trade": s.get("trade", "-"),
            "change": s.get("changepercent", "-"),
            "pricechange": s.get("pricechange", "-"),
            "volume": s.get("volume", "-"),
            "amount": s.get("amount", "-"),
            "turnover": s.get("turnoverratio", "-"),
        })
    return rows


# ─── 定时调度 ────────────────────────────────────────────

def is_trading_day(d):
    """判断是否为交易日（周一至周五且非节假日）"""
    if d.weekday() >= 5:  # 周六=5, 周日=6
        return False
    if d.strftime("%Y-%m-%d") in HOLIDAYS_2026:
        return False
    return True


def add_scheduler_log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    scheduler_logs.append({"time": ts, "msg": msg})
    if len(scheduler_logs) > 20:
        scheduler_logs.pop(0)
    print(f"[调度] {ts} {msg}")


def scheduler_task():
    """后台定时调度线程：每30分钟检查一次是否到达爬取时间"""
    triggered_today = set()  # 记录当天已触发的时间点

    # 启动时立即执行一次爬取（涨幅排行）
    add_scheduler_log("服务启动，立即执行一次涨幅排行爬取...")
    try:
        stocks = fetch_stock_data(300, "changepercent")
        filename, _ = save_to_markdown(stocks, "涨幅")
        add_scheduler_log(f"启动爬取成功，共 {len(stocks)} 条，已保存 {filename}")
    except Exception as e:
        add_scheduler_log(f"启动爬取失败: {e}")

    while True:
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        current_hm = now.strftime("%H:%M")

        # 跨天重置
        for key in list(triggered_today):
            if not key.startswith(today_str):
                triggered_today.discard(key)

        if is_trading_day(now.date()):
            for start_time, end_time, label in SCHEDULER_SCHEDULE:
                trigger_key = f"{today_str}_{label}"
                if trigger_key not in triggered_today and start_time <= current_hm <= end_time:
                    triggered_today.add(trigger_key)
                    add_scheduler_log(f"定时触发 [{start_time}-{end_time}] 涨幅排行爬取...")
                    try:
                        stocks = fetch_stock_data(300, "changepercent")
                        filename, _ = save_to_markdown(stocks, "涨幅")
                        add_scheduler_log(f"涨幅排行爬取成功，共 {len(stocks)} 条，已保存 {filename}")
                    except Exception as e:
                        add_scheduler_log(f"涨幅排行爬取失败: {e}")

        time.sleep(1800)


# ─── 历史文件列表 ────────────────────────────────────────

def list_history_files():
    if not os.path.isdir(OUTPUT_DIR):
        return []
    files = sorted(
        [f for f in os.listdir(OUTPUT_DIR) if f.endswith(".md")],
        reverse=True,
    )
    result = []
    for f in files:
        fp = os.path.join(OUTPUT_DIR, f)
        mtime = datetime.fromtimestamp(os.path.getmtime(fp)).strftime("%Y-%m-%d %H:%M:%S")
        size_kb = round(os.path.getsize(fp) / 1024, 1)
        result.append({"name": f, "mtime": mtime, "size": f"{size_kb} KB"})
    return result


# ─── HTML 页面 ───────────────────────────────────────────

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>A股数据爬取工具</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
         background: #f0f2f5; color: #333; min-height: 100vh; }
  .header { background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
             color: #fff; padding: 28px 0; text-align: center; }
  .header h1 { font-size: 26px; font-weight: 600; }
  .header p { margin-top: 8px; font-size: 14px; color: #94a3b8; }
  .container { max-width: 1300px; margin: 0 auto; padding: 24px 20px; }
  .toolbar { display: flex; align-items: center; gap: 16px; margin-bottom: 20px; flex-wrap: wrap; }
  .btn { display: inline-flex; align-items: center; gap: 6px;
         padding: 10px 24px; border: none; border-radius: 8px;
         font-size: 15px; font-weight: 500; cursor: pointer; transition: all .2s; }
  .btn-primary { background: #e53935; color: #fff; }
  .btn-primary:hover { background: #c62828; }
  .btn-primary:disabled { background: #999; cursor: not-allowed; }
  .btn-blue { background: #1565c0; color: #fff; }
  .btn-blue:hover { background: #0d47a1; }
  .btn-blue:disabled { background: #999; cursor: not-allowed; }
  .btn-blue .spinner { border-color: #fff; border-top-color: transparent; }
  .btn-outline { background: #fff; color: #333; border: 1px solid #d0d5dd; }
  .btn-outline:hover { background: #f5f5f5; }
  .status { font-size: 14px; color: #666; }
  .status.ok { color: #2e7d32; }
  .status.err { color: #c62828; }
  .card { background: #fff; border-radius: 12px; box-shadow: 0 1px 3px rgba(0,0,0,.08);
          overflow: hidden; margin-bottom: 24px; }
  .card-title { padding: 16px 20px; border-bottom: 1px solid #eee;
                font-size: 16px; font-weight: 600; display: flex;
                align-items: center; justify-content: space-between; }
  .card-title span.count { font-size: 13px; color: #999; font-weight: 400; }
  .table-wrap { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th { background: #fafafa; position: sticky; top: 0; z-index: 1; }
  th, td { padding: 10px 14px; text-align: center; border-bottom: 1px solid #f0f0f0;
           white-space: nowrap; }
  tr:hover td { background: #fafafa; }
  .up { color: #e53935; font-weight: 600; }
  .down { color: #2e7d32; font-weight: 600; }
  .flat { color: #999; }
  .history-list { padding: 8px 20px 16px; }
  .history-item { display: flex; align-items: center; justify-content: space-between;
                  padding: 10px 0; border-bottom: 1px solid #f5f5f5; }
  .history-item:last-child { border-bottom: none; }
  .history-name { font-weight: 500; font-size: 14px; }
  .history-meta { font-size: 12px; color: #999; }
  .search-box { padding: 8px 14px; border: 1px solid #d0d5dd; border-radius: 8px;
                font-size: 14px; width: 220px; outline: none; }
  .search-box:focus { border-color: #e53935; }
  .spinner { display: inline-block; width: 16px; height: 16px;
             border: 2px solid #fff; border-top-color: transparent;
             border-radius: 50%; animation: spin .6s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
  .empty { padding: 60px 20px; text-align: center; color: #999; font-size: 15px; }
  .sched-card { padding: 16px 20px; }
  .sched-status { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
  .sched-dot { width: 10px; height: 10px; border-radius: 50%; }
  .sched-dot.on { background: #2e7d32; }
  .sched-dot.off { background: #999; }
  .sched-info { font-size: 14px; }
  .sched-info strong { font-weight: 600; }
  .sched-logs { max-height: 200px; overflow-y: auto; font-size: 13px; }
  .sched-log-item { padding: 5px 0; border-bottom: 1px solid #f5f5f5; display: flex; gap: 10px; }
  .sched-log-item:last-child { border-bottom: none; }
  .sched-log-time { color: #999; white-space: nowrap; }
  .sched-log-msg { color: #333; }
</style>
</head>
<body>
<div class="header">
  <h1>A股数据爬取工具</h1>
  <p>数据来源：新浪财经 沪深A股</p>
</div>
<div class="container">
  <div class="toolbar">
    <button class="btn btn-primary" id="fetchBtn" onclick="doFetch()">
      涨幅排行
    </button>
    <button class="btn btn-blue" id="fetchTurnoverBtn" onclick="doFetchTurnover()">
      换手率排行
    </button>
    <button class="btn btn-blue" id="fetchAmountBtn" onclick="doFetchAmount()">
      成交额排行
    </button>
    <button class="btn btn-outline" id="historyBtn" onclick="loadHistory()">
      刷新历史
    </button>
    <input class="search-box" id="searchInput" placeholder="搜索代码/名称/板块..." oninput="filterTable()">
    <span class="status" id="statusText"></span>
  </div>

  <!-- 定时任务状态 -->
  <div class="card">
    <div class="card-title">
      <span>定时任务</span>
      <span class="count" id="schedTime"></span>
    </div>
    <div class="sched-card">
      <div class="sched-status">
        <span class="sched-dot" id="schedDot"></span>
        <span class="sched-info" id="schedInfo">加载中...</span>
      </div>
      <div class="sched-logs" id="schedLogs"></div>
    </div>
  </div>

  <!-- 数据表格 - 涨幅排行 -->
  <div class="card" id="tableCard" style="display:none;">
    <div class="card-title">
      <span>涨幅排行榜 Top 300</span>
      <span class="count" id="rowCount"></span>
    </div>
    <div class="table-wrap" style="max-height:600px; overflow-y:auto;">
      <table>
        <thead>
          <tr>
            <th>排名</th><th>股票代码</th><th>名称</th><th>现价</th><th>涨幅(%)</th>
            <th>涨跌额</th><th>成交量(手)</th><th>成交额</th><th>换手率(%)</th>
          </tr>
        </thead>
        <tbody id="tbody"></tbody>
      </table>
    </div>
  </div>

  <!-- 历史文件 -->
  <div class="card">
    <div class="card-title">
      <span>历史记录</span>
      <span class="count" id="histCount"></span>
    </div>
    <div class="history-list" id="historyList">
      <div class="empty">加载中...</div>
    </div>
  </div>
</div>

<script>
let allRows = [];

async function doFetch() {
  const btn = document.getElementById('fetchBtn');
  const st = document.getElementById('statusText');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> 爬取中...';
  st.className = 'status';
  st.textContent = '正在从新浪财经获取涨幅排行数据，请稍候...';

  try {
    const resp = await fetch('/api/fetch');
    const data = await resp.json();
    if (data.error) throw new Error(data.error);

    allRows = data.rows;
    renderTable(allRows);
    document.getElementById('tableCard').querySelector('.card-title span').textContent = '涨幅排行榜 Top 300';
    st.className = 'status ok';
    st.textContent = '涨幅排行爬取成功！共 ' + data.rows.length + ' 条，已保存至 ' + data.filename;
    loadHistory();
  } catch (e) {
    st.className = 'status err';
    st.textContent = '爬取失败：' + e.message;
  } finally {
    btn.disabled = false;
    btn.innerHTML = '涨幅排行';
  }
}

async function doFetchTurnover() {
  const btn = document.getElementById('fetchTurnoverBtn');
  const st = document.getElementById('statusText');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> 爬取中...';
  st.className = 'status';
  st.textContent = '正在获取换手率排行数据...';

  try {
    const resp = await fetch('/api/fetch_turnover');
    const data = await resp.json();
    if (data.error) throw new Error(data.error);
    allRows = data.rows;
    renderTable(allRows);
    document.getElementById('tableCard').querySelector('.card-title span').textContent = '换手率排行榜 Top 300';
    st.className = 'status ok';
    st.textContent = '换手率排行爬取成功！共 ' + data.rows.length + ' 条，已保存至 ' + data.filename;
    loadHistory();
  } catch (e) {
    st.className = 'status err';
    st.textContent = '换手率排行爬取失败：' + e.message;
  } finally {
    btn.disabled = false;
    btn.innerHTML = '换手率排行';
  }
}

async function doFetchAmount() {
  const btn = document.getElementById('fetchAmountBtn');
  const st = document.getElementById('statusText');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> 爬取中...';
  st.className = 'status';
  st.textContent = '正在获取成交额排行数据...';

  try {
    const resp = await fetch('/api/fetch_amount');
    const data = await resp.json();
    if (data.error) throw new Error(data.error);
    allRows = data.rows;
    renderTable(allRows);
    document.getElementById('tableCard').querySelector('.card-title span').textContent = '成交额排行榜 Top 300';
    st.className = 'status ok';
    st.textContent = '成交额排行爬取成功！共 ' + data.rows.length + ' 条，已保存至 ' + data.filename;
    loadHistory();
  } catch (e) {
    st.className = 'status err';
    st.textContent = '成交额排行爬取失败：' + e.message;
  } finally {
    btn.disabled = false;
    btn.innerHTML = '成交额排行';
  }
}

function renderTable(rows) {
  const card = document.getElementById('tableCard');
  const tbody = document.getElementById('tbody');
  const count = document.getElementById('rowCount');
  card.style.display = '';
  count.textContent = '共 ' + rows.length + ' 条';

  tbody.innerHTML = rows.map(r => {
    const v = parseFloat(r.change);
    const cls = isNaN(v) ? 'flat' : (v > 0 ? 'up' : (v < 0 ? 'down' : 'flat'));
    return '<tr>'
      + '<td>' + r.rank + '</td>'
      + '<td>' + r.code + '</td>'
      + '<td>' + r.name + '</td>'
      + '<td>' + r.trade + '</td>'
      + '<td class="' + cls + '">' + r.change + '</td>'
      + '<td class="' + cls + '">' + r.pricechange + '</td>'
      + '<td>' + r.volume + '</td>'
      + '<td>' + r.amount + '</td>'
      + '<td>' + r.turnover + '</td>'
      + '</tr>';
  }).join('');
}

function filterTable() {
  const q = document.getElementById('searchInput').value.trim().toLowerCase();
  if (!q) { renderTable(allRows); return; }
  const filtered = allRows.filter(r =>
    r.code.toLowerCase().includes(q) ||
    r.name.toLowerCase().includes(q)
  );
  renderTable(filtered);
}

async function loadHistory() {
  try {
    const resp = await fetch('/api/history');
    const data = await resp.json();
    const list = document.getElementById('historyList');
    const count = document.getElementById('histCount');
    count.textContent = data.length + ' 个文件';
    if (!data.length) {
      list.innerHTML = '<div class="empty">暂无历史记录</div>';
      return;
    }
    list.innerHTML = data.map(f =>
      '<div class="history-item">'
      + '<div><div class="history-name">' + f.name + '</div>'
      + '<div class="history-meta">' + f.mtime + ' &middot; ' + f.size + '</div></div>'
      + '<a class="btn btn-outline" href="/api/download?file=' + encodeURIComponent(f.name)
      + '" style="padding:6px 14px;font-size:13px;text-decoration:none;">下载</a>'
      + '</div>'
    ).join('');
  } catch (e) {
    document.getElementById('historyList').innerHTML =
      '<div class="empty">加载失败：' + e.message + '</div>';
  }
}

// 页面加载时自动获取历史
loadHistory();

// 定时任务状态
async function loadScheduler() {
  try {
    const resp = await fetch('/api/scheduler');
    const data = await resp.json();
    const dot = document.getElementById('schedDot');
    const info = document.getElementById('schedInfo');
    const logs = document.getElementById('schedLogs');
    const tm = document.getElementById('schedTime');

    dot.className = 'sched-dot ' + (data.is_trading_day ? 'on' : 'off');
    const dayLabel = data.is_trading_day ? '交易日' : '非交易日';
    info.innerHTML = '<strong>' + data.today + '</strong> ' + dayLabel
      + ' | 涨幅排行：<strong>11:32~11:37</strong>(mor) <strong>15:03~15:08</strong>(aft)'
      + ' | 资金流向：<strong>15:10~15:15</strong>(fund)';
    tm.textContent = '每30分钟检测';

    if (data.logs.length === 0) {
      logs.innerHTML = '<div style="color:#999;padding:8px 0;">暂无调度日志</div>';
    } else {
      logs.innerHTML = data.logs.slice().reverse().map(l =>
        '<div class="sched-log-item">'
        + '<span class="sched-log-time">' + l.time + '</span>'
        + '<span class="sched-log-msg">' + l.msg + '</span>'
        + '</div>'
      ).join('');
    }
  } catch(e) {}
}
loadScheduler();
setInterval(loadScheduler, 30000);
</script>
</body>
</html>
"""


# ─── HTTP 请求处理 ───────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {args[0]}")

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, html):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            self._html(INDEX_HTML)

        elif path == "/api/fetch":
            # 涨幅排行
            try:
                stocks = fetch_stock_data(300, "changepercent")
                filename, filepath = save_to_markdown(stocks, "涨幅")
                rows = build_table_rows(stocks)
                self._json({"rows": rows, "filename": filename, "filepath": filepath, "type": "涨幅排行"})
            except Exception as e:
                traceback.print_exc()
                self._json({"error": str(e)}, 500)

        elif path == "/api/fetch_turnover":
            # 换手率排行
            try:
                stocks = fetch_stock_data(300, "turnoverratio")
                filename, filepath = save_to_markdown(stocks, "换手率")
                rows = build_table_rows(stocks)
                self._json({"rows": rows, "filename": filename, "filepath": filepath, "type": "换手率排行"})
            except Exception as e:
                traceback.print_exc()
                self._json({"error": str(e)}, 500)

        elif path == "/api/fetch_amount":
            # 成交额排行
            try:
                stocks = fetch_stock_data(300, "amount")
                filename, filepath = save_to_markdown(stocks, "成交额")
                rows = build_table_rows(stocks)
                self._json({"rows": rows, "filename": filename, "filepath": filepath, "type": "成交额排行"})
            except Exception as e:
                traceback.print_exc()
                self._json({"error": str(e)}, 500)

        elif path == "/api/history":
            self._json(list_history_files())

        elif path == "/api/scheduler":
            now = datetime.now()
            is_td = is_trading_day(now.date())
            self._json({
                "is_trading_day": is_td,
                "today": now.strftime("%Y-%m-%d %A"),
                "schedule": [f"{s}-{e}" for s, e, _ in SCHEDULER_SCHEDULE],
                "logs": scheduler_logs[-20:],
            })

        elif path == "/api/download":
            fname = qs.get("file", [""])[0]
            # 安全检查：防止路径遍历
            if not fname or "/" in fname or "\\" in fname or ".." in fname:
                self._json({"error": "无效文件名"}, 400)
                return
            fpath = os.path.join(OUTPUT_DIR, fname)
            if not os.path.isfile(fpath):
                self._json({"error": "文件不存在"}, 404)
                return
            with open(fpath, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        else:
            self.send_error(404, "Not Found")


# ─── 启动服务 ───────────────────────────────────────────

def main():
    host, port = "127.0.0.1", 7939

    # 启动定时调度线程
    t = threading.Thread(target=scheduler_task, daemon=True)
    t.start()
    add_scheduler_log("定时调度已启动，计划时间：11:32~11:37(mor) / 15:03~15:08(aft)")

    server = HTTPServer((host, port), Handler)
    print(f"服务已启动: http://{host}:{port}")
    print("定时任务：工作日 11:32~11:37(涨幅) / 15:03~15:08(涨幅)")
    print("按 Ctrl+C 停止服务")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")
        server.server_close()


if __name__ == "__main__":
    main()
