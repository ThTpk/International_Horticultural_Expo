# -*- coding: utf-8 -*-
"""Match BOQ line items that carry a unit rate against the official 2568 book.

Matching Thai item text is approximate, so every row keeps the reference
description and a similarity score: a reader can see what was compared.
Nothing is reported as an over- or under-charge on its own; the CSV only
states the two numbers and their difference.
"""
import csv, difflib, io, re, sys

BOQ = 'csv/boq_items.csv'
REF = 'csv/std_price_2568.csv'
OUT = 'csv/price_comparison.csv'

# units that mean the same thing once spelling varies
UNIT_ALIAS = {'ลบ.ม': 'ลบ.ม.', 'ลบ.ม.': 'ลบ.ม.', 'ตร.ม': 'ตร.ม.', 'ตร.ม.': 'ตร.ม.',
              'ม.': 'เมตร', 'เมตร': 'เมตร', 'กก.': 'กก.', 'ตัน': 'ตัน',
              'ต้น': 'ต้น', 'ชุด': 'ชุด', 'แผ่น': 'แผ่น', 'เส้น': 'เส้น',
              'ท่อน': 'ท่อน', 'ตัว': 'ตัว', 'อัน': 'อัน', 'จุด': 'จุด'}
NOISE = re.compile(r'[\s\(\)\[\]\#\@\'"“”\-–—/:;,\.]+')
LEAD_NO = re.compile(r'^[\d\.]+\s*')
ROLLUP = re.compile(r'^\s*(รวม|ราคารวม|ยอดรวม|รวมราคา|รวมเป็นเงิน)')

# The BOQ and the price book name the same product differently. Each pair is
# a deliberate, auditable alias, not a fuzzy-match side effect.
SYNONYMS = [
    ('คอนกรีตโครงสร้าง', 'คอนกรีตผสมเสร็จ'),
    ('ksc', 'กกตรซม'),
    ('กก/ตรซม', 'กกตรซม'),
    ('ทรงกระบอก', ''),
    ('cylinder', ''),
    ('cylinde', ''),
    ('dai', 'ขนาด'),
]

# Two items that name different members of one of these groups are different
# products however similar the text looks: "ผนังก่ออิฐมวลเบา" scores 0.75
# against "ผนังก่ออิฐดินเผา" and would otherwise be reported as -79%.
EXCLUSIVE = [
    ['มวลเบา', 'ดินเผา', 'คอนกรีตบล็อก', 'ซีเมนตบล็อก', 'อิฐมอญ'],
    ['sr24', 'sd40', 'sd50'],
    ['ผิวเรียบ', 'ผิวข้ออ้อย'],
    ['ทรายหยาบ', 'ทรายละเอียด', 'ทรายถม'],
    ['ลูกรัง', 'หินคลุก', 'หินเกล็ด'],
    ['สี่เหลี่ยมตัน', 'รูปตัวไอ', 'เสาเข็มเจาะ'],
    ['ขัดเรียบ', 'ขัดหยาบ', 'ขัดมัน'],
]
SIZE_MM = re.compile(r'(\d+(?:\.\d+)?)\s*มม')
SIZE_IN = re.compile(r'([\d/]+)\s*นิ้ว')      # 1, 1/2, 21/2 (from "2-1/2")
# a word that changes the product: present in one description and absent in the
# other means they are not the same item, however close the rest of the text is
PRESENCE = ['คอนกรีตหยาบ', 'หกเหลี่ยม', 'กลวง', 'ชุบกัลวาไนซ์']
GRADE = re.compile(r'(\d{3})กกตรซม')      # concrete strength, after synonyms


def conflicts(a, b):
    """True when the two descriptions name different members of one group."""
    for group in EXCLUSIVE:
        ha = {g for g in group if g in a}
        hb = {g for g in group if g in b}
        if ha and hb and not (ha & hb):
            return True
    for mark in PRESENCE:
        if (mark in a) != (mark in b):
            return True
    ga, gb = set(GRADE.findall(a)), set(GRADE.findall(b))
    if bool(ga) != bool(gb):              # one names a strength, the other does not
        return True
    if ga and gb and not (ga & gb):       # both name one, and they disagree
        return True
    # A size is part of the product. If only one side states one, the two are
    # not known to be the same thing — a 2-1/2" pipe once matched a 1" pipe and
    # was reported as +143.8%.
    for rx in (SIZE_MM, SIZE_IN):
        sa, sb = set(rx.findall(a)), set(rx.findall(b))
        if bool(sa) != bool(sb):
            return True
        if sa and sb and not (sa & sb):
            return True
    return False


def norm(s):
    s = LEAD_NO.sub('', s or '')
    s = NOISE.sub('', s).lower()
    for a, b in SYNONYMS:
        s = s.replace(a, b)
    return s


def unit_of(u):
    u = (u or '').strip()
    return UNIT_ALIAS.get(u, u)


def fnum(x):
    try:
        return float(str(x).replace(',', ''))
    except Exception:
        return None


def rate_consistent(row, rate):
    """Does the material rate multiply out to the amount printed on the row?"""
    q = fnum(row.get('qty'))
    amt = fnum(row.get('mat_amount'))
    if amt is None and not fnum(row.get('lab_rate')):
        amt = fnum(row.get('total'))
    if not q or q <= 0 or amt is None:
        return True                        # nothing printed to check against
    return abs(rate * q - amt) / max(abs(amt), 1.0) < 0.05


def load_ref():
    out = []
    for r in csv.DictReader(io.open(REF, encoding='utf-8-sig')):
        mat, lab = fnum(r['material']), fnum(r['labour'])
        if mat is None and lab is None:
            continue
        out.append({'code': r['code'], 'desc': r['description'], 'unit': unit_of(r['unit']),
                    'mat': mat, 'lab': lab, 'norm': norm(r['description']),
                    'page': r['page']})
    return out


def candidates(ref, unit):
    """Reference rows whose unit can be compared with this BOQ unit."""
    if unit == 'กก.':
        return [r for r in ref if r['unit'] in ('กก.', 'ตัน')]
    return [r for r in ref if r['unit'] == unit]


def main():
    ref = load_ref()
    rows = list(csv.DictReader(io.open(BOQ, encoding='utf-8-sig')))
    out, n_match = [], 0
    n_rated = 0
    for b in rows:
        mat, lab = fnum(b['mat_rate']), fnum(b['lab_rate'])
        if mat is None and lab is None:
            continue
        if ROLLUP.match(b['description'] or ''):
            continue                       # a subtotal line, not a priced item
        n_rated += 1
        # A column that slipped during OCR puts the labour rate, or an amount,
        # in the material cell. Such a number is not a material price: one row
        # offered concrete at 518.77/cu.m against a 2,420 standard (-78.6%).
        if mat is not None and not rate_consistent(b, mat):
            mat = None
            if lab is None:
                continue
        unit = unit_of(b['unit'])
        pool = candidates(ref, unit)
        if not pool:
            continue
        nb = norm(b['description'])
        if len(nb) < 4:
            continue
        best, score = None, 0.0
        for r in pool:
            if conflicts(nb, r['norm']):
                continue
            s = difflib.SequenceMatcher(None, nb, r['norm']).ratio()
            if s > score:
                best, score = r, s
        if score < 0.60:
            continue
        # the book quotes steel per tonne; the BOQ quotes it per kilogram
        scale = 0.001 if (unit == 'กก.' and best['unit'] == 'ตัน') else 1.0
        rmat = best['mat'] * scale if best['mat'] is not None else None
        rlab = best['lab'] * scale if best['lab'] is not None else None
        # the book sometimes lists one product twice at different prices
        twins = [r['mat'] * scale for r in ref
                 if r['norm'] == best['norm'] and r['mat'] is not None]
        rec = {'ref_mat_lo': round(min(twins), 4) if twins else '',
               'ref_mat_hi': round(max(twins), 4) if twins else '',
               'ref_mat_vat': round(rmat * 1.07, 4) if rmat is not None else '',
               'book': b['book'], 'page': b['page'], 'section': b['section'],
               'boq_item': b['description'], 'unit': b['unit'], 'qty': b['qty'],
               'boq_mat_rate': b['mat_rate'], 'boq_lab_rate': b['lab_rate'],
               'ref_code': best['code'], 'ref_item': best['desc'],
               'ref_unit': best['unit'], 'ref_page': best['page'],
               'ref_mat_rate': '' if rmat is None else round(rmat, 4),
               'ref_lab_rate': '' if rlab is None else round(rlab, 4),
               'match_score': round(score, 3),
               'match_quality': 'exact' if score >= 0.90 else
                                'good' if score >= 0.75 else
                                'weak' if score >= 0.65 else 'loose'}
        for side, bv, rv in (('mat', mat, rmat), ('lab', lab, rlab)):
            if bv is not None and rv not in (None, 0):
                rec['%s_diff_pct' % side] = round((bv - rv) / rv * 100, 1)
            else:
                rec['%s_diff_pct' % side] = ''
        # the book's prices exclude VAT and delivery, so this is the fairer gap
        rec['mat_diff_vat_pct'] = (round((mat - rmat * 1.07) / (rmat * 1.07) * 100, 1)
                                   if (mat is not None and rmat) else '')
        out.append(rec)
        n_match += 1
    fields = ['book', 'page', 'section', 'boq_item', 'unit', 'qty',
              'boq_mat_rate', 'ref_mat_rate', 'mat_diff_pct',
              'ref_mat_vat', 'mat_diff_vat_pct', 'ref_mat_lo', 'ref_mat_hi',
              'boq_lab_rate', 'ref_lab_rate', 'lab_diff_pct',
              'ref_code', 'ref_item', 'ref_unit', 'ref_page',
              'match_score', 'match_quality']
    with open(OUT, 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(out)
    byq = {}
    for r in out:
        byq[r['match_quality']] = byq.get(r['match_quality'], 0) + 1
    print('%d of %d priced BOQ rows matched (%.0f%%) -> %s'
          % (n_match, n_rated, 100.0 * n_match / max(n_rated, 1), OUT))
    print('  by quality:', byq)


if __name__ == '__main__':
    main()
