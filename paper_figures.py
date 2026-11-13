"""Conservatively select original framework figures from arXiv HTML/PDF."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import logging
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from lxml import html
from PIL import Image, ImageChops
import pymupdf as fitz


EXTRACTOR_VERSION = 7


def caption_score(caption, model_name=''):
    value = ' '.join(caption.lower().split())
    if not re.search(r'\b(?:fig(?:ure)?\.?\s*\d+)', value):
        return 0
    body = re.sub(r'^.*?\bfig(?:ure)?\.?\s*\d+\s*[:.]*\s*', '', value, count=1)
    description = re.split(r'[.!?]\s+', body, maxsplit=1)[0][:220]
    score = 0
    for pattern, points in [
        (r'\barchitec(?:ture\b|-)', 14), (r'\bframework\b', 13),
        (r'\bpipeline\b|\bworkflow\b|flowchart|flow chart|flow of information', 12),
        (r'\boverall\b|\bproposed\b', 3), (r'\boverview\b', 8),
        (r'\bschematic\b|block diagram|model structure', 10),
        (r'study design|data flow|information flow|computation graph|local-update flow|training and inference|feedback loop|temporal pathway|single-value embedding|from configuration to panel', 12),
    ]:
        if re.search(pattern, description):
            score += points
    beginning = description
    if re.search(r'\bmotivation\b|\bablations?\b|\bsensitivity\b|training curve|error bar|performance comparison|prediction results|forecasting results|distribution of|location map|heatmap|boxplot|relative preference|top-\d|cross-architecture|cross-asset contrast|qualitative forecast|forecast visualization|architecture comparison', beginning):
        score -= 25
    named_overview = bool(model_name and model_name.lower() in value and 'overview' in beginning)
    named_overview = named_overview or bool(re.search(r'Overview of (?:the )?[A-Z][A-Za-z0-9-]*[A-Z0-9][A-Za-z0-9-]*[.:]', caption))
    if named_overview:
        score += 4
    # Generic experimental overviews and architecture comparisons are not model diagrams.
    if re.search(r'\boverview\b', value) and not named_overview and not re.search(r'architecture|framework|pipeline|workflow|proposed|model|method|system|approach|design', value):
        score -= 10
    if re.search(r'comparison of|comparison between|quantitative|statistic|benchmark results', beginning):
        score -= 15
    if re.search(r'main empirical findings', beginning):
        score -= 25
    if re.search(r'(?:CoCo|Context as Covariates).*Description', caption):
        score += 12
    return score


def figure_number(caption):
    match = re.search(r'\b(?:Figure|Fig\.?)\s*(\d+)', caption, re.I)
    return 'Figure ' + match.group(1) if match else '原文框架图'


def html_candidates(raw, source_url, model_name=''):
    tree = html.fromstring(raw)
    candidates = []
    for node in tree.xpath('//figure'):
        # Exclude subfigure captions, tables and algorithm pseudocode.
        captions = node.xpath('./figcaption')
        if not captions:
            continue
        caption = ' '.join(' '.join(c.itertext()) for c in captions)
        caption = ' '.join(caption.split())
        if not re.search(r'\b(?:Figure|Fig\.?)\s*\d+', caption, re.I):
            continue
        score = caption_score(caption, model_name)
        if score < 10:
            continue
        images = node.xpath('.//img[contains(concat(" ",normalize-space(@class)," ")," ltx_graphics ")]/@src')
        if not images:
            images = node.xpath('.//img[not(contains(@class,"ltx_math"))]/@src')
        candidates.append({'caption': caption, 'score': score, 'number': figure_number(caption),
                           'anchor': node.get('id', ''), 'images': [urljoin(source_url, src) for src in images]})
    return sorted(candidates, key=lambda c: -c['score'])


class ArxivFetcher:
    def __init__(self, cache):
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.last_request = 0.0

    def get(self, url):
        if urlparse(url).scheme != 'https' or urlparse(url).hostname not in ('arxiv.org', 'export.arxiv.org'):
            raise ValueError('Unexpected figure source host')
        cache_path = self.cache / hashlib.sha256(url.encode()).hexdigest()
        if cache_path.exists() and time.time() - cache_path.stat().st_mtime < 86400:
            return cache_path.read_bytes()
        for attempt in range(2):
            time.sleep(max(0, 3.1 - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            try:
                request = Request(url, headers={'User-Agent': 'WeeklyTSReport/1.0 (personal academic figure digest)'})
                with urlopen(request, timeout=35) as response:
                    if urlparse(response.url).hostname not in ('arxiv.org', 'export.arxiv.org'):
                        raise ValueError('Unexpected arXiv redirect')
                    raw = response.read(50 * 1024 * 1024 + 1)
                if len(raw) > 50 * 1024 * 1024:
                    raise ValueError('Source exceeds 50 MB')
                cache_path.write_bytes(raw)
                return raw
            except HTTPError as exc:
                if exc.code not in (429, 500, 502, 503, 504) or attempt:
                    raise
                time.sleep(6)
            except (URLError, TimeoutError):
                if attempt:
                    raise
                time.sleep(3)


def save_image(raw, destination):
    try:
        with Image.open(BytesIO(raw)) as source:
            source.load()
            if source.width < 180 or source.height < 70:
                raise ValueError('Image is too small for a legible model diagram')
            image = source.convert('RGBA')
            background = Image.new('RGBA', image.size, 'white')
            background.alpha_composite(image)
            image = background.convert('RGB')
    except (OSError, SyntaxError):
        # SVG and PDF source graphics retain their original layout when rasterized.
        kind = 'pdf' if raw.startswith(b'%PDF') else 'svg'
        with fitz.open(stream=raw, filetype=kind) as document:
            pixmap = document[0].get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False)
            image = Image.open(BytesIO(pixmap.tobytes('png'))).convert('RGB')
    # Trim the source's outer whitespace, without modifying the figure itself.
    difference = ImageChops.difference(image, Image.new('RGB', image.size, 'white'))
    box = difference.point(lambda v: 255 if v > 20 else 0).getbbox()
    if box:
        pad = 12
        image = image.crop((max(0, box[0]-pad), max(0, box[1]-pad), min(image.width, box[2]+pad), min(image.height, box[3]+pad)))
    image.thumbnail((2400, 2400))
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, 'PNG', optimize=True)
    return image.size


def pdf_candidates(document, model_name=''):
    candidates = []
    for page in document:
        blocks = page.get_text('dict', flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']
        for block in blocks:
            if block.get('type') != 0:
                continue
            lines = block.get('lines', [])
            for index, line in enumerate(lines):
                value = ''.join(span['text'] for span in line.get('spans', []))
                if not re.match(r'^\s*(?:Figure|Fig\.?)\s*\d+\s*[:.]', value, re.I):
                    continue
                tail = lines[index:index+14]
                caption = ' '.join(''.join(span['text'] for span in row['spans']) for row in tail)
                caption = re.sub(r'(?<=[a-z])-\s+(?=[a-z])', '', ' '.join(caption.split()))
                score = caption_score(caption, model_name)
                if score >= 10:
                    rect = fitz.Rect(tail[0]['bbox'])
                    for row in tail[1:]:
                        rect |= fitz.Rect(row['bbox'])
                    candidates.append({'caption': caption, 'score': score, 'number': figure_number(caption),
                                       'page': page.number, 'caption_rect': rect})
    return sorted(candidates, key=lambda c: -c['score'])


def figure_clip(page, caption_rect):
    """Find graphics immediately above a caption, respecting one/two-column layout."""
    middle = page.rect.width / 2
    full_width = (caption_rect.width > page.rect.width * .58 or
                  (caption_rect.x0 < middle-20 and caption_rect.x1 > middle+20))
    if full_width:
        left, right = 20, page.rect.width - 20
    elif caption_rect.x0 < page.rect.width / 2:
        left, right = 20, page.rect.width / 2
    else:
        left, right = page.rect.width / 2, page.rect.width - 20
    region = fitz.Rect(left, max(20, caption_rect.y0-520), right, caption_rect.y0-2)
    rectangles = [fitz.Rect(info['bbox']) for info in page.get_image_info()]
    rectangles += list(page.cluster_drawings(x_tolerance=12, y_tolerance=12))
    rectangles = [r for r in rectangles if r.width > 5 and r.height > 5 and r.get_area() < page.rect.get_area()*.9
                  and r.y1 <= caption_rect.y0 + 8 and region.intersects(r)
                  and r.x0 >= left-10 and r.x1 <= right+10]
    if not rectangles:
        return None
    seed = max(rectangles, key=lambda r: r.y1)
    if caption_rect.y0 - seed.y1 > 75:
        return None
    selected = [seed]
    while True:
        boundary = fitz.Rect(selected[0])
        for rect in selected[1:]:
            boundary |= rect
        expanded = fitz.Rect(boundary.x0-24, boundary.y0-60, boundary.x1+24, boundary.y1+12)
        additions = [r for r in rectangles if r not in selected and expanded.intersects(r)]
        if not additions:
            break
        selected.extend(additions)
    boundary = fitz.Rect(selected[0])
    for rect in selected[1:]:
        boundary |= rect
    # Include nearby text-only labels, which are absent from vector drawing boxes.
    text_lines = []
    for block in page.get_text('dict', flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']:
        if block.get('type') == 0:
            length = sum(len(span['text']) for line in block.get('lines', []) for span in line['spans'])
            text_lines.extend(dict(line, block_length=length) for line in block.get('lines', []))
    original = fitz.Rect(boundary)
    nearby = fitz.Rect(boundary.x0-40, boundary.y0-16, boundary.x1+40, caption_rect.y0-2)
    for line in text_lines:
        rect = fitz.Rect(line['bbox'])
        outside = rect.x1 < original.x0 or rect.x0 > original.x1
        if outside and line['block_length'] > 180:
            continue
        if rect.y0 < original.y0 and line['block_length'] > 180:
            continue
        if rect.y1 < caption_rect.y0-2 and nearby.intersects(rect) and rect.y0 >= boundary.y0-16:
            boundary |= rect
    if boundary.width < 110 or boundary.height < 45:
        return None
    top = max(20, boundary.y0-7)
    # Paragraph lines just above a diagram can fall inside generous graphic bounds.
    for line in text_lines:
        rect = fitz.Rect(line['bbox'])
        text = ''.join(span['text'] for span in line.get('spans', []))
        if len(text) >= 75 and rect.width > (right-left)*.6 and top <= rect.y0 < top+50:
            top = max(top, rect.y1+4)
    return fitz.Rect(max(left, boundary.x0-9), top,
                     min(right, boundary.x1+9), min(caption_rect.y0-2, boundary.y1+10))


def extract_framework(paper, fetcher, output_dir):
    aid = paper['arxiv_id']
    if not re.fullmatch(r'\d{4}\.\d{4,5}(?:v\d+)?', aid):
        raise ValueError('Invalid arXiv ID')
    destination = Path(output_dir) / 'assets' / (aid + '-framework.png')
    html_url = 'https://arxiv.org/html/' + aid
    failures = []
    preferred_number = None
    model_name = paper['title'].split(':', 1)[0].strip() if ':' in paper['title'] else ''
    if len(model_name) > 45:
        model_name = ''
    try:
        candidates = html_candidates(fetcher.get(html_url), html_url, model_name)
        if candidates:
            best = candidates[0]
            preferred_number = best['number']
            # Multi-panel and inline-vector figures use PDF cropping to keep their layout.
            if len(best['images']) == 1:
                size = save_image(fetcher.get(best['images'][0]), destination)
                return {'status': 'available', 'path': 'assets/' + destination.name,
                        'caption': best['caption'], 'number': best['number'],
                        'source_url': html_url + '#' + best['anchor'], 'image_url': best['images'][0],
                        'method': 'html_original', 'selection_score': best['score'], 'pixels': list(size)}
    except (HTTPError, URLError, TimeoutError, ValueError, OSError, fitz.FileDataError) as exc:
        failures.append('HTML: ' + type(exc).__name__)
    pdf_url = 'https://arxiv.org/pdf/' + aid
    try:
        with fitz.open(stream=fetcher.get(pdf_url), filetype='pdf') as document:
            candidates = pdf_candidates(document, model_name)
            if preferred_number:
                candidates.sort(key=lambda c: (c['number'] == preferred_number, c['score']), reverse=True)
            for selected in candidates:
                page = document[selected['page']]
                clip = figure_clip(page, selected['caption_rect'])
                if clip is None:
                    continue
                raw = page.get_pixmap(matrix=fitz.Matrix(2.8, 2.8), clip=clip, alpha=False).tobytes('png')
                size = save_image(raw, destination)
                return {'status': 'available', 'path': 'assets/' + destination.name,
                        'caption': selected['caption'], 'number': selected['number'],
                        'source_url': pdf_url + '#page=' + str(page.number+1), 'page': page.number+1,
                        'method': 'pdf_crop', 'selection_score': selected['score'],
                        'crop_rect': list(clip), 'pixels': list(size)}
        return {'status': 'not_found', 'reason': '原文中未识别到明确的模型或方法框架图。', 'source_url': pdf_url}
    except (HTTPError, URLError, TimeoutError, ValueError, OSError, fitz.FileDataError) as exc:
        failures.append('PDF: ' + type(exc).__name__)
        return {'status': 'unavailable', 'reason': '原文图片暂时无法获取，保留论文链接供查阅。',
                'source_url': pdf_url, 'errors': failures}


def enrich_figures(data, output_dir, cache_dir):
    output_dir = Path(output_dir)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    fetcher = ArxivFetcher(cache_dir / 'requests')
    counts = {}
    for index, paper in enumerate(data['papers'], 1):
        aid = paper['arxiv_id']
        logging.info('读取原文框架图 %s/%s: %s', index, len(data['papers']), aid)
        record = cache_dir / (aid + '.json')
        result = None
        if record.exists() and time.time()-record.stat().st_mtime < 86400:
            cached = json.loads(record.read_text(encoding='utf-8'))
            if cached.get('extractor_version') == EXTRACTOR_VERSION and (cached.get('status') != 'available' or (output_dir / cached['path']).exists()):
                result = cached
        if result is None:
            result = extract_framework(paper, fetcher, output_dir)
            result['extractor_version'] = EXTRACTOR_VERSION
            record.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        paper['framework_figure'] = result
        counts[result['status']] = counts.get(result['status'], 0) + 1
        logging.info('框架图结果 %s: %s', aid, result['status'])
    data['figures_enabled'] = True
    data['figure_counts'] = counts
    data['figures_generated_at'] = datetime.now(timezone.utc).isoformat()
    logging.info('框架图统计：%s', counts)
    return data
