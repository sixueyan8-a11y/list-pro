#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
爬取东方财富网A股当日涨幅排行榜前300的股票数据
"""

import json
import os
import re
import urllib.request
from datetime import datetime


def fetch_page(page_num, page_size=100):
    """获取指定页码的股票数据"""
    url = (
        f"https://push2.eastmoney.com/api/qt/clist/get?"
        f"pn={page_num}&pz={page_size}&po=1&np=1"
        "&ut=bd1d9ddb04089700cf9c27f6f7426281"
        "&fltt=2&invt=2"
        "&fid=f3"
        "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"
        "&fields=f12,f14,f3,f5,f10,f8,f100"
        "&cb=jQuery_callback"
    )

    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://quote.eastmoney.com/",
    }

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8")

    match = re.search(r"jQuery_callback\((.*)\)", raw, re.DOTALL)
    if not match:
        raise ValueError("无法解析API返回数据")

    data = json.loads(match.group(1))

    if data.get("data") is None or data["data"].get("diff") is None:
        raise ValueError("API返回数据为空，可能非交易时间")

    return data["data"]["diff"]


def fetch_stock_data(total=300):
    """从东方财富网API获取A股涨幅排行前300的数据（分页获取）"""
    all_stocks = []
    page_size = 100
    pages_needed = (total + page_size - 1) // page_size

    for page in range(1, pages_needed + 1):
        print(f"  正在获取第 {page}/{pages_needed} 页...")
        stocks = fetch_page(page, page_size)
        all_stocks.extend(stocks)
        if len(stocks) < page_size:
            break

    return all_stocks[:total]


def format_value(val):
    """格式化可能为 '-' 的值"""
    if val == "-" or val is None:
        return "-"
    return str(val)


def save_to_markdown(stocks, output_dir):
    """将股票数据保存为Markdown文件"""
    now = datetime.now()
    today = now.strftime("%Y%m%d")
    suffix = "mor" if now.hour < 15 else "aft"
    filepath = os.path.join(output_dir, f"{today}_list_{suffix}.md")

    lines = []
    lines.append(f"# A股涨幅排行榜 Top 300 ({today})")
    lines.append("")
    lines.append("| 排名 | 股票代码 | 名称 | 涨幅(%) | 成交量(手) | 量比 | 换手率(%) | 所属板块 |")
    lines.append("| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")

    for i, stock in enumerate(stocks, 1):
        code = format_value(stock.get("f12"))
        name = format_value(stock.get("f14"))
        change_pct = format_value(stock.get("f3"))
        volume = stock.get("f5")
        if volume not in ("-", None):
            volume = str(volume)
        else:
            volume = "-"
        vol_ratio = format_value(stock.get("f10"))
        turnover = format_value(stock.get("f8"))
        sector = format_value(stock.get("f100"))

        lines.append(f"| {i} | {code} | {name} | {change_pct} | {volume} | {vol_ratio} | {turnover} | {sector} |")

    lines.append("")
    lines.append(f"> 数据来源：东方财富网 | 爬取时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("")

    os.makedirs(output_dir, exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    return filepath


def main():
    output_dir = "/Users/yangsq410/Desktop/BlistData"

    print("正在从东方财富网获取A股涨幅排行数据...")
    stocks = fetch_stock_data()
    print(f"成功获取 {len(stocks)} 条股票数据")

    filepath = save_to_markdown(stocks, output_dir)
    print(f"数据已保存至: {filepath}")


if __name__ == "__main__":
    main()
