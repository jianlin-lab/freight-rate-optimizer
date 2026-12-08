"""可审计的运输决策工具。只依赖 Python 标准库。"""
import csv
import hashlib
import io
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

FIELDS = ('Carrier', 'Orig_Port', 'Dest_Port', 'Min_Weight_Quant', 'Max_Weight_Quant',
          'Service_Level', 'Min_Cost', 'Rate', 'Mode_DSC', 'TPT_Day_Count', 'Carrier_Type')


def number(value, label, minimum=Decimal('0'), maximum=Decimal('1000000000000')):
    if isinstance(value, bool):
        raise ValueError(f'{label}必须是数字')
    try:
        n = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f'{label}必须是有效数字') from None
    if not n.is_finite() or not minimum <= n <= maximum:
        raise ValueError(f'{label}须在{minimum}至{maximum}之间')
    return n


@dataclass(frozen=True)
class Quote:
    line: int
    carrier: str
    origin: str
    destination: str
    low: Decimal
    high: Decimal
    service: str
    minimum: Decimal
    rate: Decimal
    mode: str
    days: Decimal
    carrier_type: str


class RateBook:
    def __init__(self, content, name='FreightRates.csv'):
        if isinstance(content, bytes):
            try:
                content = content.decode('utf-8-sig')
            except UnicodeDecodeError:
                content = content.decode('gb18030')
        reader = csv.DictReader(io.StringIO(content.lstrip('\ufeff')))
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError('费率表表头为空或存在重复字段')
        missing = set(FIELDS) - set(reader.fieldnames)
        if missing:
            raise ValueError('费率表缺少字段：' + '、'.join(sorted(missing)))
        quotes, seen, errors = [], set(), []
        self.duplicates = 0
        self.row_count = 0
        for line, r in enumerate(reader, 2):
            if line > 50001:
                raise ValueError('单次最多导入50000条费率')
            self.row_count += 1
            try:
                if None in r or any(r.get(k) is None for k in FIELDS):
                    raise ValueError('列数与表头不一致')
                s = {k: r[k].strip() for k in FIELDS}
                for k in ('Carrier', 'Orig_Port', 'Dest_Port', 'Service_Level', 'Mode_DSC', 'Carrier_Type'):
                    if not s[k] or len(s[k]) > 100:
                        raise ValueError(f'{k}不能为空或超过100字')
                low, high = number(s['Min_Weight_Quant'], '重量下限'), number(s['Max_Weight_Quant'], '重量上限')
                if low > high:
                    raise ValueError('重量下限大于上限')
                q = Quote(line, s['Carrier'], s['Orig_Port'].upper(), s['Dest_Port'].upper(), low, high,
                          s['Service_Level'], number(s['Min_Cost'], '最低收费'), number(s['Rate'], '单价'),
                          s['Mode_DSC'].upper(), number(s['TPT_Day_Count'], '运输天数'), s['Carrier_Type'])
                key = tuple(getattr(q, f) for f in q.__dataclass_fields__ if f != 'line')
                if key in seen:
                    self.duplicates += 1
                else:
                    quotes.append(q)
                    seen.add(key)
            except ValueError as exc:
                errors.append(f'第{line}行：{exc}')
        if errors:
            raise ValueError('费率表未导入，原数据保留。' + '；'.join(errors[:8]) + (f'；共{len(errors)}行错误' if len(errors) > 8 else ''))
        if not quotes:
            raise ValueError('费率表没有可用报价')
        self.quotes = tuple(quotes)
        self.name = name[:150]
        self.digest = hashlib.sha256(content.encode('utf-8')).hexdigest()
        routes = {}
        for q in quotes:
            routes.setdefault((q.origin, q.destination), []).append(q)
        self.routes = {key: tuple(value) for key, value in routes.items()}

    def info(self):
        return {'name': self.name, 'sha256': self.digest, 'rows': self.row_count, 'quotes': len(self.quotes),
                'duplicates': self.duplicates, 'carriers': len({q.carrier for q in self.quotes}),
                'routes': [{'origin': a, 'destination': b} for a, b in sorted(self.routes)],
                'zero_days': sum(q.days == 0 for q in self.quotes),
                'same_port': sum(q.origin == q.destination for q in self.quotes)}


def validate_order(order):
    weight = number(order.get('weight', ''), '货物总重量', Decimal('0.01'))
    if weight != weight.quantize(Decimal('.01')):
        raise ValueError('重量最多保留两位小数；系统不会自动舍入后匹配区间')
    origin = str(order.get('origin', '')).strip().upper()
    destination = str(order.get('destination', '')).strip().upper()
    if not re.fullmatch(r'[A-Z0-9_-]{1,40}', origin) or not re.fullmatch(r'[A-Z0-9_-]{1,40}', destination):
        raise ValueError('请填写有效的起运港代码和目的港代码')
    raw_days = order.get('max_days')
    days = None if raw_days is None or str(raw_days).strip() == '' else number(raw_days, '最大运输天数', maximum=Decimal('36500'))
    return weight, origin, destination, days


def money(x):
    return format(x.quantize(Decimal('.01'), rounding=ROUND_HALF_UP), '.2f')


def compare(book, order):
    weight, origin, dest, days = validate_order(order)
    rows = book.routes.get((origin, dest), ())
    matched = [q for q in rows if q.low <= weight <= q.high]
    candidates = []
    for q in matched:
        variable = weight * q.rate
        raw = max(q.minimum, variable)
        rounded = raw.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
        candidates.append({'line': q.line, 'carrier': q.carrier, 'service': q.service, 'mode': q.mode,
                           'days': str(q.days), 'low': str(q.low), 'high': str(q.high), 'rate': str(q.rate),
                           'minimum': str(q.minimum), 'variable': str(variable), 'raw_cost': str(raw),
                           'cost': format(rounded, '.2f'), 'eligible': days is None or q.days <= days,
                           'minimum_applied': q.minimum >= variable, 'carrier_type': q.carrier_type})
    # 比较实际以两位小数结算的金额；同价按时效、承运商和原行号稳定排序。
    candidates.sort(key=lambda c: (Decimal(c['cost']), Decimal(c['days']), c['carrier'], c['line']))
    eligible = [c for c in candidates if c['eligible']]
    recommendation = eligible[0] if eligible else None
    alternative = min(candidates, key=lambda c: (Decimal(c['days']), Decimal(c['cost']), c['line'])) if candidates and not eligible else None
    if not rows:
        status, explanation = 'no_route', '费率表中没有这条路线，请核对港口代码或导入新的报价。'
    elif not matched:
        status, explanation = 'no_weight', '路线存在，但当前重量不属于任何闭区间；不会跨档或外推价格。'
    elif not eligible:
        status, explanation = 'no_deadline', '当前时效要求下没有合规方案。最快备选仅供调整约束，未作为推荐。'
    else:
        status = 'ok'
        explanation = f"在{len(eligible)}条符合条件的报价中，{recommendation['carrier']}以{recommendation['cost']}计价单位获得最低结算价；运输时效{recommendation['days']}天。"
    warnings = ['原始费率表未声明币种及重量单位。输入重量与单价须采用同一口径，金额以计价单位展示。',
                '计费假设：总费用=max(最低收费,重量×单价)，金额四舍五入至两位小数；不含表中未提供的税费或附加费。']
    if any(c['days'] == '0' for c in candidates):
        warnings.append('存在0天时效报价，按原表保留；实际承运前应向承运商核实。')
    if origin == dest:
        warnings.append('起运港与目的港相同，按原始报价匹配；请确认业务含义。')
    baseline = max((Decimal(c['cost']) for c in eligible), default=Decimal(0))
    savings = baseline - Decimal(recommendation['cost']) if recommendation else Decimal(0)
    return {'order': {'weight': str(weight), 'origin': origin, 'destination': dest, 'max_days': str(days) if days is not None else None,
                      'order_id': str(order.get('order_id', '单笔订单'))[:100]},
            'status': status, 'explanation': explanation, 'candidates': candidates, 'recommendation': recommendation,
            'fastest_alternative': alternative, 'eligible_count': len(eligible), 'matched_count': len(matched),
            'savings': money(savings), 'savings_baseline': money(baseline), 'warnings': warnings,
            'source': book.info(), 'trace': [
                {'tool': '校验订单', 'detail': f'{origin} → {dest}，重量{weight}，最大天数{days if days is not None else "不限"}'},
                {'tool': '检索费率', 'detail': f'精确路线命中{len(rows)}条；闭区间重量匹配{len(matched)}条'},
                {'tool': '核算成本', 'detail': '逐行使用Decimal计算最低收费与重量乘积，保留原始金额与源行号'},
                {'tool': '约束优化', 'detail': f'满足时效{len(eligible)}条，按结算价、时效、承运商排序'},
                {'tool': '生成简报', 'detail': explanation}]}


def parse_text(text):
    if not isinstance(text, str) or len(text) > 3000:
        raise ValueError('需求描述最多3000字')
    ports = re.findall(r'(?<![A-Z0-9])PORT\d{1,6}(?![A-Z0-9])', text.upper())
    weights = re.findall(r'(?<![\d.])([+-]?\d+(?:\.\d+)?)\s*(?:公斤|千克|kg|KG|重量单位)', text)
    if len(ports) != 2 or len(weights) != 1:
        raise ValueError('请明确两个PORT港口代码和一个重量，例如：800公斤从PORT08送至PORT09，最多3天。')
    deadlines = re.findall(r'(?:最多|不超过|限时|最长|最大|要求|在)\s*([+-]?\d+(?:\.\d+)?)\s*天|(?<![\d.])([+-]?\d+(?:\.\d+)?)\s*天内', text)
    if len(deadlines) > 1:
        raise ValueError('检测到多个时效值，请保留一个最大运输天数')
    if not deadlines and re.search(r'[\d.]\s*天|明天|后天|当天', text):
        raise ValueError('时效表述不明确，请写“最多3天”或“3天内”')
    # 来源和目的由显式方向标记确认，不把逆序描述误当作先后顺序。
    start = re.search(r'(?:从|由|起运港(?:代码)?[：:\s]*)\s*(PORT\d{1,6})', text.upper())
    end = re.search(r'(?:送至|送到|运往|发往|目的港(?:代码)?[：:\s]*|到|至)\s*(PORT\d{1,6})', text.upper())
    if not start or not end:
        raise ValueError('请写明方向，例如“从PORT08送至PORT09”，或“起运港PORT08，目的港PORT09”')
    origin, destination = start.group(1), end.group(1)
    if sorted([origin, destination]) != sorted(ports):
        raise ValueError('港口方向存在歧义，请使用结构化表单确认')
    result = {'weight': weights[0], 'origin': origin, 'destination': destination,
              'max_days': next((v for v in deadlines[0] if v), None) if deadlines else None}
    validate_order(result)
    return result


def batch_compare(book, content):
    reader = csv.DictReader(io.StringIO(content.lstrip('\ufeff')))
    if not {'weight', 'origin', 'destination'} <= set(reader.fieldnames or []):
        raise ValueError('订单CSV须包含weight、origin、destination；可选order_id、max_days')
    results = []
    for i, row in enumerate(reader, 2):
        if len(results) >= 200:
            raise ValueError('每批最多200个订单')
        try:
            if None in row:
                raise ValueError('列数与表头不一致')
            result = compare(book, row)
            result['csv_line'] = i
            results.append(result)
        except ValueError as exc:
            results.append({'status': 'invalid', 'csv_line': i, 'order': {'order_id': row.get('order_id') or f'第{i}行'}, 'explanation': str(exc)})
    if not results:
        raise ValueError('订单CSV为空')
    total = sum(Decimal(x['recommendation']['cost']) for x in results if x.get('recommendation'))
    return {'results': results, 'total_cost': money(total), 'success': sum(x['status'] == 'ok' for x in results),
            'failed': sum(x['status'] != 'ok' for x in results), 'source': book.info()}
