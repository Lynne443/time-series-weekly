"""arXivDaily weekly digest. No LLM key or stored password required."""
from __future__ import annotations
import argparse
import ctypes
from ctypes import wintypes
from datetime import date, datetime, timedelta, timezone
import getpass
import http.cookiejar
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import Request, build_opener, HTTPCookieProcessor
from urllib.error import HTTPError, URLError
from xml.sax.saxutils import escape

from lxml import html, etree
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, HRFlowable
from figure_layout import FrameworkFigure

ROOT = Path(__file__).resolve().parent
BASE = 'https://www.arxivdaily.com'
TZ = timezone(timedelta(hours=8))


class Blob(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]


def protect(data: bytes, decrypt=False) -> bytes:
    """Windows DPAPI: session is usable only by the same Windows account."""
    buf = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    dst = Blob()
    func = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not func(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.pbData)


def text_of(node):
    return ' '.join(node.text_content().split())


def ai_summary_of(detail):
    paragraphs = detail.xpath('//*[@id="paper-summary"]//p')
    return ' '.join(text_of(p) for p in paragraphs).strip()


def figure_catalog_of(detail):
    scripts = detail.xpath('//script[@id="paper-figure-catalog"]/text()')
    if not scripts:
        sources = detail.xpath('//*[@data-paper-figures-source]/@data-paper-figures-source')
        return {'groups': [], 'complete': False, 'source_url': sources[0] if sources else ''}
    catalog = json.loads(scripts[0])
    if not isinstance(catalog, dict) or not isinstance(catalog.get('groups', []), list):
        raise RuntimeError('arXivDaily 图片目录结构已变化。')
    return catalog


class Client:
    def __init__(self, persist_session=None):
        self.jar = http.cookiejar.CookieJar()
        self.persist_session = os.name == 'nt' if persist_session is None else persist_session
        self.path = ROOT / '.session.dpapi'
        self.opener = build_opener(HTTPCookieProcessor(self.jar))
        self.last_request = 0.0
        if self.persist_session and self.path.exists():
            for item in json.loads(protect(self.path.read_bytes(), decrypt=True)):
                self.jar.set_cookie(http.cookiejar.Cookie(**item))

    def save(self):
        if not self.persist_session:
            return
        keys = ['version', 'name', 'value', 'port', 'port_specified', 'domain',
                'domain_specified', 'domain_initial_dot', 'path', 'path_specified',
                'secure', 'expires', 'discard', 'comment', 'comment_url', 'rfc2109']
        data = [{**{k: getattr(c, k) for k in keys}, 'rest': c._rest} for c in self.jar]
        self.path.write_bytes(protect(json.dumps(data).encode()))

    def get(self, url, data=None):
        if urlparse(url).netloc != urlparse(BASE).netloc:
            raise RuntimeError('Refusing to request an unexpected host.')
        body = urlencode(data).encode() if data is not None else None
        delays = (3, 6, 15, 30) if data is None else (3, 6)
        for attempt in range(len(delays) + 1):
            time.sleep(max(0, 1.2 - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            try:
                req = Request(url, data=body, headers={'User-Agent': 'WeeklyTSReport/1.0 (personal academic digest)'})
                with self.opener.open(req, timeout=45) as r:
                    final_url = r.url
                    raw = r.read()
                if '/login' in urlparse(final_url).path and '/login' not in urlparse(url).path:
                    raise RuntimeError('登录会话已失效。云端请检查 ARXIVDAILY_USERNAME / ARXIVDAILY_PASSWORD；本地请运行 login.cmd。')
                return html.fromstring(raw, base_url=final_url)
            except HTTPError as e:
                if e.code not in (429, 500, 502, 503, 504) or attempt == len(delays):
                    raise
                retry = (e.headers or {}).get('Retry-After', '')
                delay = max(delays[attempt], int(retry) if retry.isdigit() else 0)
                logging.warning('网站返回 HTTP %s，等待 %s 秒后重试。', e.code, delay)
                time.sleep(delay)
            except (URLError, TimeoutError):
                if attempt == len(delays):
                    raise
                time.sleep(delays[attempt])

    def login(self, username, password):
        page = self.get(BASE + '/login')
        csrf = page.xpath('//input[@name="csrf_token"]/@value')
        if not csrf:
            raise RuntimeError('网站登录页面结构已变化：未找到 CSRF token。')
        result = self.get(BASE + '/login', {'csrf_token': csrf[0], 'username': username, 'password': password})
        if result.xpath('//form[.//input[@name="password"]]'):
            raise RuntimeError('登录未成功，请核对账号密码或在网站检查账号状态。')
        self.save()
        logging.info('登录成功%s；未保存密码。', '，已加密保存会话' if self.persist_session else '，本次运行使用临时会话')


def previous_week(today=None):
    today = today or datetime.now(TZ).date()
    monday = today - timedelta(days=today.weekday())
    return monday - timedelta(days=7), monday - timedelta(days=1)


def direction(title, abstract):
    rules = [
        (r'foundation|pre.?train|zero.?shot|few.?shot|基础模型|预训练|零样本|少样本', '基础模型与迁移预测'),
        (r'probabilistic|uncertainty|quantile|概率预测|不确定性|分位数', '概率预测与不确定性'),
        (r'diffusion|flow matching|扩散模型|流匹配', '生成式预测'),
        (r'large language|\bllm\b|language model|大语言模型|语言模型', '语言模型辅助预测'),
        (r'graph|spatio.?temporal|图神经|时空预测', '图学习与时空预测'),
        (r'frequency|spectral|fourier|wavelet|频域|频谱|傅里叶|小波', '频域与多尺度预测'),
        (r'long.?term|long.?horizon|长期预测|长时预测', '长期时间序列预测'),
        (r'multivariate|多变量', '多变量时间序列预测'),
        (r'traffic|交通', '交通预测'),
        (r'energy|electric|power load|电力|负荷', '能源与负荷预测'),
        (r'financial|stock|金融|股票', '金融时间序列预测'),
    ]
    hits = [label for pattern, label in rules if re.search(pattern, title, re.I)]
    if not hits:
        hits = [label for pattern, label in rules if re.search(pattern, abstract, re.I)]
    return ' / '.join(hits[:2]) or '通用时间序列预测'


SERIES_CONTEXT = re.compile(
    r'\b(?:time[\s-]+series|spatio[\s-]?temporal|(?:uni|multi)variate series|'
    r'energy demand|electricity (?:demand|load|price)|power (?:load|generation|output)|'
    r'traffic (?:flow|speed|volume|forecast\w*)|pedestrian flow|(?:stock|commodity) prices?|'
    r'sales|streamflow|precipitation|weather|temperature|wind (?:speed|power)|'
    r'solar (?:power|irradiance)|future (?:observations|values))\b|'
    r'时间序列|时[序空]|(?:电力|用电|能源)负荷|交通流|股价|销量|径流|降水|气温|风[速电]|光伏', re.I)
FORECAST_TASK = re.compile(
    r'\b(?:forecast\w*|predict\w* (?:the )?future|future (?:\w+ ){0,2}predict\w*|'
    r'(?:multi[\s-]?step|multi[\s-]?horizon|long[\s-]?horizon) predict\w*|'
    r'time[\s-]+series predict\w*)\b|预报|预测', re.I)
OTHER_FORECAST = re.compile(
    r'\b(?:events?|video|(?:video |future |next )?frames?|actions?)'
    r'[\s-]+(?:anticipat|forecast|predict|generat)\w*\b|'
    r'\b(?:anticipat|forecast|predict|generat)\w* (?:the )?(?:next |future )?'
    r'(?:events?|video(?: frames)?|frames?|actions?)\b|'
    r'\btemporal knowledge graph\b|(?:事件|视频|视频帧|下一帧|动作)(?:预报|预测|生成)|时序知识图谱', re.I)
NON_FORECAST_TITLE = re.compile(
    r'\b(?:classifi\w*|anomaly detection|imputation)\b|分类|异常检测|缺失值填补', re.I)


def is_relevant(title, *abstracts):
    def has_forecasting_scope(clause):
        return (SERIES_CONTEXT.search(clause) and FORECAST_TASK.search(clause)
                and not OTHER_FORECAST.search(clause))

    if has_forecasting_scope(title):
        return True
    if OTHER_FORECAST.search(title) or NON_FORECAST_TITLE.search(title):
        return False
    if FORECAST_TASK.search(title) and any(SERIES_CONTEXT.search(abstract) and not OTHER_FORECAST.search(abstract)
                                           for abstract in abstracts):
        return True
    return any(has_forecasting_scope(clause) for abstract in abstracts
               for clause in re.split(r'[。；！？;!?]|\.(?=\s+[A-Z])', abstract))


def search_papers(client, keyword, category, start, end):
    params = {'q': keyword, 'search_in': 'all', 'sort': 'time',
              'date_from': start.isoformat(), 'date_to': end.isoformat()}
    if category:
        params['category'] = f'subcat:{category}'
    first_url = BASE + '/?' + urlencode(params)
    url = first_url
    seen_pages, papers = set(), {}
    expected_count = None
    while url:
        if url in seen_pages:
            raise RuntimeError('检测到循环分页，停止以避免生成不完整周报。')
        seen_pages.add(url)
        logging.info('检索 %s / %s，第 %s 页', keyword, category or '全部分类', len(seen_pages))
        try:
            page = client.get(url)
        except HTTPError as exc:
            if exc.code not in (502, 503, 504) or start >= end:
                raise
            # Repeat both halves without retaining partial pages from the failed query.
            mid = start + timedelta(days=(end - start).days // 2)
            logging.warning('整段检索失败，分段重查 %s 至 %s。', start, end)
            _, left = search_papers(client, keyword, category, start, mid)
            _, right = search_papers(client, keyword, category, mid + timedelta(days=1), end)
            return first_url, {**left, **right}
        if len(seen_pages) == 1:
            count = page.xpath('//*[contains(@class,"directory-count-value")]//strong/text()')
            if count and count[0].replace(',', '').isdigit():
                expected_count = int(count[0].replace(',', ''))
        cards = page.xpath('//article[contains(concat(" ",normalize-space(@class)," ")," paper-card ")]')
        if not cards:
            # A login/error/redesigned page must never masquerade as an empty week.
            content = text_of(page)
            if expected_count != 0 and not any(t in content for t in ['暂无论文', '没有找到', '暂无匹配', '未找到', '共 0 篇']):
                raise RuntimeError('未识别到论文列表或明确的空结果提示，请检查网站页面。')
        for card in cards:
            scripts = card.xpath('.//script[@data-paper-share-json]/text()')
            if not scripts:
                raise RuntimeError('论文元数据结构已变化。')
            meta = json.loads(scripts[0])
            arxiv_id = meta['arxiv_id']
            stamp = card.get('data-paper-updated', meta.get('updated', ''))[:10]
            if not start.isoformat() <= stamp <= end.isoformat():
                raise RuntimeError(f'{arxiv_id}: 网站返回了统计日期外的论文 {stamp}。')
            if arxiv_id in papers:
                continue
            titles = card.xpath('.//h2//a')
            if not titles:
                raise RuntimeError(f'{arxiv_id}: 缺少题目。')
            categories = meta.get('categories', [])
            if category and category not in categories:
                raise RuntimeError(f'{arxiv_id}: 网站返回了 {category} 分类外的论文。')
            papers[arxiv_id] = {'arxiv_id': arxiv_id, 'title': text_of(titles[0]),
                                  'date': stamp, 'status': meta.get('submission_label', ''),
                                  'url': meta['arxiv_url'], 'categories': categories}
        nexts = page.xpath('//nav[contains(@class,"pagination")]//a[contains(normalize-space(.),"下一页")]/@href')
        url = urljoin(BASE, nexts[0]) if nexts else None
    if expected_count is not None and len(papers) != expected_count:
        raise RuntimeError(f'分页完整性检查失败：网站显示 {expected_count} 篇，实际收集 {len(papers)} 篇。')
    return first_url, papers


def arxiv_candidates(fetcher, keywords, categories, start, end):
    """Use the public Atom feed for discovery, including cross-lists and revisions."""
    subjects = ' OR '.join('cat:' + category for category in categories)
    terms = ' OR '.join(f'all:"{word}"' if ' ' in word or '-' in word or not word.isascii()
                        else 'all:' + word for word in keywords)
    query = f'({subjects}) AND ({terms})'
    searches, papers = [], {}
    # A paper submitted before the weekend may be posted on Monday.
    earliest = start - timedelta(days=4)
    offset = 0
    while True:
        url = 'https://export.arxiv.org/api/query?' + urlencode(dict(
            search_query=query, sortBy='lastUpdatedDate', sortOrder='descending',
            start=offset, max_results=100))
        logging.info('读取 arXiv 公开索引，起始位置 %s', offset)
        feed = etree.fromstring(fetcher.get(url), parser=etree.XMLParser(resolve_entities=False, no_network=True))
        rows = feed.findall('{*}entry')
        total = int(feed.findtext('{*}totalResults'))
        if not rows or int(feed.findtext('{*}startIndex')) != offset:
            raise RuntimeError('arXiv 索引分页不完整。')
        searches.append({'url': url, 'count': len(rows)})
        for row in rows:
            match = re.fullmatch(r'https?://arxiv\.org/abs/(\d{4}\.\d{4,5})v(\d+)', row.findtext('{*}id', ''))
            if not match:
                raise RuntimeError('arXiv 索引返回了异常条目。')
            aid, version = match.groups()
            updated = date.fromisoformat(row.findtext('{*}updated')[:10])
            cats = [c.get('term') for c in row.findall('{*}category')]
            if not (earliest if version == '1' else start) <= updated <= end or not set(categories).intersection(cats):
                continue
            papers[aid] = dict(arxiv_id=aid, title=' '.join(row.findtext('{*}title').split()),
                               date=updated.isoformat(), categories=cats, url='https://arxiv.org/abs/' + aid,
                               status='新提交' if version == '1' else '版本更新',
                               abstract_en=' '.join(row.findtext('{*}summary', '').split()))
        offset += len(rows)
        if updated < earliest or offset >= total:
            return papers, searches


def collect(client, keywords, start, end, categories=(), index=None):
    keywords = [keywords] if isinstance(keywords, str) else keywords
    if not keywords:
        raise ValueError('请设置至少一个检索词。')
    papers, searches = {}, []
    if index is not None:
        papers, searches = arxiv_candidates(index, keywords, categories, start, end)
    else:
        for keyword in keywords:
            for category in categories or (None,):
                url, matches = search_papers(client, keyword, category, start, end)
                searches.append({'keyword': keyword, 'category': category, 'url': url, 'count': len(matches)})
                papers.update(matches)

    selected, excluded = [], []
    for i, paper in enumerate(papers.values(), 1):
        if index is not None and not is_relevant(paper['title'], paper['abstract_en']):
            excluded.append({key: paper[key] for key in ('arxiv_id', 'title', 'url')})
            continue
        logging.info('读取标题与摘要 %s/%s: %s', i, len(papers), paper['arxiv_id'])
        try:
            detail = client.get(BASE + '/papers/' + paper['arxiv_id'])
        except HTTPError as exc:
            if index is None or exc.code != 404:
                raise
            excluded.append({'arxiv_id': paper['arxiv_id'], 'reason': '网站尚未收录'})
            continue
        if index is not None:
            stamps = detail.xpath('//time[@class="paper-reader-published"]/@datetime')
            if paper['status'] == '新提交' and stamps and re.fullmatch(r'\d{4}-\d{2}-\d{2}', stamps[0]):
                paper['date'] = stamps[0]
            if not start.isoformat() <= paper['date'] <= end.isoformat():
                excluded.append({'arxiv_id': paper['arxiv_id'], 'reason': '不在周报日期内'})
                continue
        cn = detail.xpath('//*[@id="paper-abstract-cn"]//*[contains(@class,"paper-reader-abstract")]')
        en = detail.xpath('//*[@id="paper-abstract-en"]//*[contains(@class,"paper-reader-abstract")]')
        paper['abstract_zh'] = text_of(cn[0]) if cn else ''
        paper['abstract_en'] = text_of(en[0]) if en else paper.get('abstract_en', '')
        if index is not None and (len(paper['abstract_zh']) < 30 or not ai_summary_of(detail)):
            excluded.append({'arxiv_id': paper['arxiv_id'], 'reason': '网站中文摘要或 AI 总结缺失'})
            continue
        if len(paper['abstract_zh']) < 30:
            raise RuntimeError(f'{paper["arxiv_id"]}: 缺少完整中文摘要，未生成周报。')
        if categories and not is_relevant(paper['title'], paper['abstract_en'], paper['abstract_zh']):
            excluded.append({key: paper[key] for key in ('arxiv_id', 'title', 'url')})
            continue
        paper['ai_summary'] = ai_summary_of(detail)
        if not paper['ai_summary']:
            raise RuntimeError(f'{paper["arxiv_id"]}: 缺少网站 AI 总结，未生成周报。')
        paper['direction'] = direction(paper['title'], paper['abstract_zh'])
        paper['source'] = BASE + '/papers/' + paper['arxiv_id']
        paper['figure_catalog'] = figure_catalog_of(detail)
        selected.append(paper)
    client.save()
    logging.info('检索去重后 %s 篇，标题与摘要筛选后收录 %s 篇', len(papers), len(selected))
    return {'keyword': '、'.join(keywords), 'categories': list(categories),
            'start': start.isoformat(), 'end': end.isoformat(),
            'generated_at': datetime.now(TZ).isoformat(), 'search_url': searches[0]['url'],
            'searches': searches, 'excluded_papers': excluded,
            'candidate_source': 'arxiv_api' if index is not None else 'arxivdaily',
            'date_basis': ('新稿按 arXivDaily 发布日，修订稿或无完整发布日期的论文按 arXiv 更新日（UTC）。'
                           if index is not None else 'arXivDaily 页面日期（含新提交和版本更新）。') +
                          '同一 arXiv ID 每周只收录一次。',
            'papers': sorted(selected, key=lambda p: (p['date'], p['arxiv_id']), reverse=True)}


DIRECT_FORECAST = re.compile(
    r'\btime[\s‐‑–-]+series(?:\s+\w+){0,2}\s+(?:forecast\w*|prediction)\b|'
    r'\bforecast\w* (?:of |for )?(?:\w+ ){0,2}time[\s-]+series\b|'
    r'(?:时间序列|时序)(?:数据|的|多步|长期|概率|数值){0,2}预测', re.I)
SERIES_TERMS = re.compile(r'\btime[\s‐‑–-]+series\b|时间序列|时序数据', re.I)
NUMERIC_TARGET = re.compile(
    r'\b(?:traffic|drainage flow|streamflow|runoff|load|power|energy|electricity|demand|solar|wind|'
    r'prices?|sales|weather|precipitation|temperature|glucose|liquidity|emissions|rainfall|'
    r'consumption|volatility|exchange rates?|water level|irradiance|discharge)\b|'
    r'负荷|电价|能耗|光伏|风速|流量|需求量|股价|销量|径流|气温|温度|血糖|降水|排放量', re.I)
OTHER_TARGET = re.compile(
    r'\b(?:occupancy|motion|trajectory|trajectories|video|action anticipation|'
    r'world models?|interaction order|outbreaks?|remaining useful life|event streams?|'
    r'point processes?|3d detection|flood detection|temporal knowledge graphs?)\b|'
    r'占用预测|视频生成|轨迹预测|动作预测|世界模型|事件发生|剩余使用寿命', re.I)


def forecast_score(paper):
    """Favor explicit time-series forecasting over incidental benchmark mentions."""
    title = paper['title']
    if OTHER_FORECAST.search(title) or OTHER_TARGET.search(title):
        return 0
    if DIRECT_FORECAST.search(title):
        return 100
    if NON_FORECAST_TITLE.search(title):
        return 0
    abstract = paper.get('abstract_en', '') + '。' + paper.get('abstract_zh', '')
    summary = paper.get('ai_summary', '')
    title_task = FORECAST_TASK.search(title)
    if title_task and SERIES_TERMS.search(title):
        return 95
    if DIRECT_FORECAST.search(summary) or DIRECT_FORECAST.search(abstract[:300]):
        return 90
    if title_task and SERIES_TERMS.search(abstract):
        return 85
    if SERIES_TERMS.search(title) and FORECAST_TASK.search(summary):
        return 80
    if title_task and NUMERIC_TARGET.search(title) and FORECAST_TASK.search(abstract):
        if re.search(r'\b(?:traffic|load|solar|wind|demand|temperature|glucose|electricity)\b', title, re.I):
            return 78
        return 75
    if DIRECT_FORECAST.search(abstract) and FORECAST_TASK.search(summary):
        return 70
    if NUMERIC_TARGET.search(summary) and re.search(r'多步预测|多步预报|预测未来数值', summary):
        return 65
    return 0


def rank_candidates(data):
    for paper in data['papers']:
        paper['relevance_score'] = forecast_score(paper)
    ranked = [p for p in data['papers'] if p['relevance_score']]
    ranked.sort(key=lambda p: (p['relevance_score'], p['date'], p['arxiv_id']), reverse=True)
    logging.info('聚焦时间序列预测后保留 %s 篇候选', len(ranked))
    data['papers'] = ranked


def render(data, output):
    font = Path(os.environ.get('REPORT_CJK_FONT') or (
        str(Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'msyh.ttc')
        if os.name == 'nt' else '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc'))
    if not font.is_file():
        raise RuntimeError('缺少中文字体，请安装 fonts-wqy-microhei 或设置 REPORT_CJK_FONT。')
    pdfmetrics.registerFont(TTFont('YaHei', str(font), subfontIndex=0))
    symbols = Path(os.environ.get('REPORT_SYMBOL_FONT') or (
        str(Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'segoeui.ttf')
        if os.name == 'nt' else '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'))
    pdfmetrics.registerFont(TTFont('Symbols', str(symbols)))
    glyphs = pdfmetrics.getFont('YaHei').face.charToGlyph
    fallback_glyphs = pdfmetrics.getFont('Symbols').face.charToGlyph
    def rich(value):
        parts = []
        for ch in value:
            if ord(ch) in glyphs or ch.isspace():
                parts.append(escape(ch))
            elif ord(ch) in fallback_glyphs:
                parts.append('<font name="Symbols">' + escape(ch) + '</font>')
            else:
                raise RuntimeError(f'字体缺少字符 U+{ord(ch):04X}，请配置字体后重新排版。')
        return ''.join(parts)
    navy, muted = colors.HexColor('#19384D'), colors.HexColor('#657481')
    body = ParagraphStyle('body', fontName='YaHei', fontSize=10, leading=17,
                          wordWrap='CJK', spaceAfter=10, textColor=navy,
                          allowWidows=0, allowOrphans=0)
    heading = ParagraphStyle('heading', parent=body, fontSize=13, leading=20,
                             spaceBefore=15, spaceAfter=8, keepWithNext=True)
    small = ParagraphStyle('small', parent=body, fontSize=8, leading=13, textColor=muted)
    paper_direction = ParagraphStyle('paper_direction', parent=body, keepWithNext=True)
    paper_meta = ParagraphStyle('paper_meta', parent=small, keepWithNext=True)
    figure_label = ParagraphStyle('figure_label', parent=body, fontSize=10, leading=15, spaceAfter=0)
    figure_source = ParagraphStyle('figure_source', parent=small, spaceAfter=0)
    summary_style = ParagraphStyle('ai_summary', parent=body,
                                   backColor=colors.HexColor('#EFF5F9'), borderPadding=8,
                                   spaceBefore=6, spaceAfter=15)
    title = ParagraphStyle('title', parent=body, fontSize=24, leading=34, spaceAfter=14)
    indexed = data.get('candidate_source') == 'arxiv_api'
    scope = '检索词：' + escape(data['keyword']) + '　来源：' + ('arXiv、arXivDaily' if indexed else 'arXivDaily')
    if data.get('categories'):
        scope += '　分类：' + escape('、'.join(data['categories']))
    story = [Paragraph('时间序列预测论文周报', title),
             Paragraph(f'{data["start"]} 至 {data["end"]} · 共 {len(data["papers"])} 篇', heading),
             Paragraph(scope, body),
             Paragraph('统计口径：' + escape(data['date_basis']), small),
             Paragraph('AI总结与完整中文摘要均来自 arXivDaily；方向根据题目与摘要自动归类。', small),
             HRFlowable(width='100%', thickness=1, color=colors.HexColor('#D8E4EC')), Spacer(1, 10)]
    if not data['papers']:
        story.append(Paragraph('本统计周期内未检索到匹配论文。', body))
    if data.get('selection_target'):
        story.append(Paragraph('按时间序列预测相关性排序，每篇均附模型或方法框架图。', small))
        if len(data['papers']) < 20:
            story.append(Paragraph('本周符合主题且有可用框架图的论文不足 20 篇，按实际数量收录。', small))
    elif data.get('figures_enabled'):
        counts = data.get('figure_counts', {})
        story.append(Paragraph(f'框架图：已附 {counts.get("available", 0)} 篇；其余论文在文末标明缺失或暂无法获取。', small))
    for n, p in enumerate(data['papers'], 1):
        if not p.get('ai_summary', '').strip():
            raise RuntimeError(f'{p["arxiv_id"]}: 数据缺少 AI 总结，请重新抓取或补齐后排版。')
        story.extend([
            Paragraph(f'{n:02d}. ' + rich(p['title']), heading),
            Paragraph(escape(f'方向：{p["direction"]}'), paper_direction),
            Paragraph(escape(f'{p["date"]} · {p["arxiv_id"]} · {p["status"]}'), paper_meta),
            Paragraph('AI总结：' + rich(p['ai_summary']), summary_style),
            Paragraph('中文摘要：' + rich(p['abstract_zh']) +
                      f'<br/>论文链接：<link href="{escape(p["url"])}" color="#1B6D9B">{escape(p["url"])}</link>', body)])
        if data.get('figures_enabled'):
            figure = p.get('framework_figure', {})
            if figure.get('status') == 'available':
                source_url = escape(figure['source_url'])
                if figure.get('method') in ('paper_pdf_manual', 'paper_pdf_crop'):
                    source_text = f'来源：论文原文 PDF 第 {figure["page"]} 页。'
                    source_label = '打开原文图所在页'
                else:
                    source_text = '来源：arXivDaily 论文图片。'
                    source_label = '打开网站配图'
                paths = figure.get('paths', [figure['path']])
                for index, image_path in enumerate(paths, 1):
                    path = (output.parent / image_path).resolve()
                    if not path.is_relative_to(output.parent.resolve()) or not path.is_file():
                        raise RuntimeError(f'{p["arxiv_id"]}: 框架图文件缺失或路径无效。')
                    suffix = f'（{index}/{len(paths)}）' if len(paths) > 1 else ''
                    story.append(FrameworkFigure(path,
                        '模型框架图 · ' + escape(figure['number']) + suffix,
                        f'{source_text}<link href="{source_url}" color="#1B6D9B">{source_label}</link>',
                        figure_label, figure_source))
                story.append(Spacer(1, 12))
            else:
                story.append(Paragraph('模型框架图：' + escape(figure.get('reason', '未在原文识别到明确框架图。')), small))
        story.append(HRFlowable(width='100%', thickness=.5, color=colors.HexColor('#D8E4EC')))
    story.extend([Spacer(1, 16), Paragraph('检索记录', heading)])
    if indexed:
        story.append(Paragraph(f'<link href="{escape(data["search_url"])}" color="#1B6D9B">打开 arXiv 公开检索（按更新时间滚动）</link>', small))
    elif data.get('categories'):
        for category in data['categories']:
            links = [f'<link href="{escape(search["url"])}" color="#1B6D9B">{escape(search["keyword"])}</link>'
                     for search in data['searches'] if search['category'] == category]
            story.append(Paragraph(escape(category) + '　' + '　'.join(links), small))
    else:
        story.append(Paragraph(f'<link href="{escape(data["search_url"])}" color="#1B6D9B">打开本周 arXivDaily 检索结果</link>', small))
    story.append(Paragraph('生成时间：' + escape(data['generated_at'][:19].replace('T', ' ')) + '（UTC+8）', small))
    def footer(c, doc):
        c.setFont('YaHei', 8)
        c.setFillColor(muted)
        c.drawString(42, 26, 'arXivDaily | time series forecasting')
        c.drawRightString(A4[0]-42, 26, str(doc.page))
    temp = output.with_suffix('.tmp.pdf')
    SimpleDocTemplate(str(temp), pagesize=A4, rightMargin=42, leftMargin=42,
                      topMargin=38, bottomMargin=42, title='时间序列预测论文周报',
                      author='时序周报agent').build(story, onFirstPage=footer, onLaterPages=footer)
    temp.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--login', action='store_true')
    parser.add_argument('--cloud', action='store_true', help='Use environment credentials and an in-memory session')
    parser.add_argument('--start', type=date.fromisoformat)
    parser.add_argument('--end', type=date.fromisoformat)
    parser.add_argument('--render-json', type=Path)
    parser.add_argument('--add-figures', action='store_true', help='Add original framework figures to an existing report JSON')
    args = parser.parse_args()
    (ROOT / 'logs').mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                        handlers=[logging.StreamHandler(), logging.FileHandler(ROOT/'logs'/'agent.log', encoding='utf-8')])
    config = json.loads((ROOT / 'config.json').read_text(encoding='utf-8-sig'))
    username = os.environ.get('ARXIVDAILY_USERNAME') or config.get('username', '')
    if args.render_json:
        data = json.loads(args.render_json.read_text(encoding='utf-8'))
    else:
        client = Client(persist_session=False if args.cloud else None)
        if args.cloud:
            password = os.environ.pop('ARXIVDAILY_PASSWORD', '')
            if not username or not password:
                raise RuntimeError('请在 GitHub 仓库 Actions Secrets 中配置 ARXIVDAILY_USERNAME 和 ARXIVDAILY_PASSWORD。')
            client.login(username, password)
            del password
        if args.login:
            if args.cloud:
                return
            password = os.environ.pop('ARXIVDAILY_PASSWORD', None) or getpass.getpass('arXivDaily password: ')
            client.login(username, password)
            return
        if bool(args.start) != bool(args.end):
            parser.error('--start and --end must be used together')
        start, end = (args.start, args.end) if args.start else previous_week()
        if start > end:
            parser.error('start must be before end')
        index = None
        if config.get('candidate_source') == 'arxiv_api':
            from paper_figures import ArxivFetcher
            index = ArxivFetcher(ROOT / 'cache' / 'index' / datetime.now(TZ).strftime('%Y%m%d%H'))
        data = collect(client, config.get('keywords') or config['keyword'], start, end,
                       categories=config.get('categories', ()), index=index)
    dest = ROOT / 'reports'
    dest.mkdir(exist_ok=True)
    target = config.get('selection_target')
    if target:
        if not isinstance(target, int) or not 20 <= target <= 30:
            raise ValueError('精选篇数必须在 20 至 30 之间。')
        rank_candidates(data)
    if args.add_figures or (not args.render_json and (target or config.get('include_framework_figures', True))):
        from paper_figures import enrich_figures
        data = enrich_figures(data, dest, ROOT / 'cache' / 'framework_figures', target=target)
    if target:
        from paper_figures import select_illustrated
        select_illustrated(data, dest, target)
    stem = f'time_series_forecasting_{data["start"]}_{data["end"]}'
    (dest / (stem + '.json')).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    output = dest / (stem + '.pdf')
    render(data, output)
    logging.info('完成：%s，收录 %s 篇论文', output, len(data['papers']))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        logging.exception('运行失败；请查看日志。')
        sys.exit(1)
