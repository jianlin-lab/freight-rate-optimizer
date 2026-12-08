"""独立HTML、CSV和Word简报，不依赖Office或第三方包。"""
import csv
import io
import json
from datetime import datetime
from html import escape
from zipfile import ZipFile, ZIP_DEFLATED
from xml.sax.saxutils import escape as xml_escape


def lines(result):
    o = result['order']
    rec = result['recommendation']
    text = ['物流运输方案比价与优化简报', f'生成时间：{datetime.now().astimezone().isoformat(timespec="seconds")}',
            f"订单：{o['order_id']}  路线：{o['origin']} → {o['destination']}",
            f"重量：{o['weight']}（费率表重量单位）  最大运输天数：{o['max_days'] or '不限'}",
            f"结论：{result['explanation']}"]
    if rec:
        text += [f"推荐承运商：{rec['carrier']}  服务：{rec['service']}  方式：{rec['mode']}",
                 f"计费：max({rec['minimum']}, {o['weight']} × {rec['rate']}) = {rec['raw_cost']}，结算{rec['cost']}计价单位",
                 f"源CSV行号：{rec['line']}  重量档：[{rec['low']}, {rec['high']}]",
                 f"较当前同约束最高报价{result['savings_baseline']}节省{result['savings']}计价单位（报价内比较）"]
    elif result['fastest_alternative']:
        a = result['fastest_alternative']
        text.append(f"最快备选：{a['carrier']}，{a['days']}天，{a['cost']}计价单位；未满足当前时效，需调整要求。")
    text += ['计费口径与提示'] + result['warnings']
    text += ['智能体工具轨迹'] + [f"{i+1}. {t['tool']}：{t['detail']}" for i, t in enumerate(result['trace'])]
    text += [f"来源：{result['source']['name']}  SHA256：{result['source']['sha256']}"]
    return text


def csv_report(result):
    f = io.StringIO(newline='')
    writer = csv.writer(f)
    writer.writerow(['源行号', '承运商', '运输方式', '服务', '时效天数', '最低收费', '单位费率', '重量乘积', '结算总价', '满足时效', '重量下限', '重量上限'])
    for c in result['candidates']:
        values = [c[k] for k in ['line', 'carrier', 'mode', 'service', 'days', 'minimum', 'rate', 'variable', 'cost']] + ['是' if c['eligible'] else '否', c['low'], c['high']]
        # 用户导入字符串不作为电子表格公式执行。
        writer.writerow(["'" + str(v) if str(v).startswith(('=', '+', '-', '@', '\t', '\r')) else v for v in values])
    return ('\ufeff' + f.getvalue()).encode('utf-8')


def html_report(result):
    body = ''.join('<p>' + escape(s) + '</p>' for s in lines(result)[1:])
    rows = ''.join('<tr>' + ''.join('<td>' + escape(str(v)) + '</td>' for v in [c['line'], c['carrier'], c['mode'], c['days'], c['cost'], '是' if c['eligible'] else '否']) + '</tr>' for c in result['candidates'])
    return ('<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><title>物流运输比价简报</title><style>body{font:15px/1.65 Microsoft YaHei,sans-serif;max-width:980px;margin:40px auto;padding:0 24px;color:#172b2d}h1{font-size:26px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border:1px solid #d9d9d9;padding:8px;text-align:left}th{background:#eff5f3}p{overflow-wrap:anywhere}@media print{button{display:none}body{margin:0}}</style><button onclick="print()">打印或保存为PDF</button><h1>物流运输方案比价与优化简报</h1>' + body + '<h2>完整可用报价</h2><table><tr><th>源行号</th><th>承运商</th><th>方式</th><th>天数</th><th>结算价</th><th>满足时效</th></tr>' + rows + '</table></html>').encode('utf-8')


def docx_report(result):
    def p(text, title=False):
        style = '<w:b/><w:sz w:val="32"/>' if title else '<w:sz w:val="22"/>'
        return '<w:p><w:pPr><w:spacing w:after="140"/></w:pPr><w:r><w:rPr><w:rFonts w:ascii="Calibri" w:eastAsia="微软雅黑"/>' + style + '</w:rPr><w:t xml:space="preserve">' + xml_escape(text) + '</w:t></w:r></w:p>'
    text = lines(result)
    paras = p(text[0], True) + ''.join(p(x) for x in text[1:]) + p('完整可用报价', True)
    for c in result['candidates']:
        paras += p(f"CSV第{c['line']}行｜{c['carrier']}｜{c['mode']}｜{c['service']}｜{c['days']}天｜{c['cost']}计价单位｜时效{'符合' if c['eligible'] else '不符合'}")
    document = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + paras + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>'
    parts = {'[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
             '_rels/.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
             'word/document.xml': document}
    buf = io.BytesIO()
    with ZipFile(buf, 'w', ZIP_DEFLATED) as z:
        for name, value in parts.items():
            z.writestr(name, value.encode('utf-8'))
    return buf.getvalue()


def batch_csv(result):
    f = io.StringIO(newline='')
    writer = csv.writer(f)
    writer.writerow(['订单号', 'CSV行号', '状态', '承运商', '费用', '天数', '说明'])
    for r in result['results']:
        c = r.get('recommendation') or {}
        row = [r['order']['order_id'], r['csv_line'], r['status'], c.get('carrier', ''), c.get('cost', ''), c.get('days', ''), r['explanation']]
        writer.writerow(["'" + str(v) if str(v).startswith(('=', '+', '-', '@', '\t', '\r')) else v for v in row])
    return ('\ufeff' + f.getvalue()).encode('utf-8')
