"""Prefer arXivDaily figure catalogs and fall back to the original PDF."""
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


EXTRACTOR_VERSION = 11


def misleading_caption(caption):
    return bool(re.search(
        r'\bstudy design\b|out-of-sample forecasts|data preprocessing pipeline|'
        r'data generation pipeline|prediction results|forecasting results|'
        r'forecast visualization|architecture comparison|location map|'
        r'error distribution|ablation study|performance comparison|'
        r'training and inference (?:costs?|times?|latency|speed|memory|efficiency)\b', caption[:150], re.I))


def describes_model_flow(description, model_name=''):
    """Identify method diagrams described by their components or operation."""
    if re.search(r'\b(?:results?|accuracy|costs?|latency|runtime|curves?|comparison|'
                 r'benchmark|dataset|ablation|performance|errors?|examples?)\b', description, re.I):
        return False
    if model_name and re.match(re.escape(model_name) + r'\s+forecasting overview\b', description, re.I):
        return True
    return bool(re.search(
        r'\bbackbone\b.{0,65}\badapter\b|^training and inference (?:with|of|for)\b|'
        r'^overview of (?:the )?[\w -]{1,65}attention mechanism\b|'
        r'^flow ?chart of .{0,55}\b(?:lstm|gru|transformer|forecaster|forecasting model)\b',
        description, re.I))


def caption_score(caption, model_name=''):
    if misleading_caption(caption):
        return 0
    value = ' '.join(caption.lower().split())
    if not re.search(r'\b(?:fig(?:ure)?\.?\s*\d+)', value):
        return 0
    body = re.sub(r'^.*?\bfig(?:ure)?\.?\s*\d+\s*[:.]*\s*', '', value, count=1)
    description = re.split(r'[.!?]\s+', body, maxsplit=1)[0][:220]
    score = 17 if describes_model_flow(description, model_name) else 0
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
    with Image.open(BytesIO(raw)) as source:
        source.load()
        if source.width < 180 or source.height < 70:
            raise ValueError('Website image is too small for a legible framework')
        image = source.convert('RGBA')
        background = Image.new('RGBA', image.size, 'white')
        background.alpha_composite(image)
        image = background.convert('RGB')
    difference = ImageChops.difference(image, Image.new('RGB', image.size, 'white'))
    box = difference.point(lambda v: 255 if v > 20 else 0).getbbox()
    if box:
        image = image.crop((max(0, box[0]-12), max(0, box[1]-12), min(image.width, box[2]+12), min(image.height, box[3]+12)))
    image.thumbnail((2400, 2400))
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, 'PNG', optimize=True)
    return image.size


def catalog_candidates(paper):
    catalog = paper.get('figure_catalog', {})
    model_name = paper['title'].split(':', 1)[0].strip() if ':' in paper['title'] else ''
    if len(model_name) > 45:
        model_name = ''
    candidates = []
    for group in catalog.get('groups', []):
        if not isinstance(group, dict) or not group.get('images'):
            continue
        caption = group.get('label', '') + ': ' + group.get('caption', '')
        score = caption_score(caption, model_name)
        if score >= 10:
            candidates.append(dict(group, score=score, full_caption=caption))
    return sorted(candidates, key=lambda item: -item['score'])


def website_dynamic_groups(raw, source_url):
    """Mirror the site's gallery loader for figures not in its initial catalog."""
    tree = html.fromstring(raw)
    groups = []
    for node in tree.xpath('//figure[not(ancestor::figure)]'):
        captions = node.xpath('./figcaption')
        if not captions:
            continue
        caption = ' '.join(' '.join(c.itertext()) for c in captions)
        caption = ' '.join(caption.split())
        match = re.match(r'^\s*((?:Figure|Fig\.?)\s*\d+)\s*[:.]?\s*', caption, re.I)
        if not match:
            continue
        images = node.xpath('.//img[contains(concat(" ",normalize-space(@class)," ")," ltx_graphics ")]/@src')
        if images:
            groups.append({'label': match[1], 'caption': caption[match.end():],
                           'images': [{'url': urljoin(source_url, src)} for src in images],
                           'original': source_url+'#'+node.get('id', '')})
    return groups


def extract_framework(paper, fetcher, output_dir):
    aid = paper['arxiv_id']
    if not re.fullmatch(r'\d{4}\.\d{4,5}(?:v\d+)?', aid):
        raise ValueError('Invalid arXiv ID')
    source = paper.get('source', 'https://www.arxivdaily.com/papers/' + aid)
    candidates = catalog_candidates(paper)
    catalog = paper.get('figure_catalog', {})
    gallery_source = catalog.get('source_url', '')
    if not candidates and not catalog.get('complete') and gallery_source:
        try:
            groups = website_dynamic_groups(fetcher.get(gallery_source), gallery_source)
            catalog['groups'] = catalog.get('groups', []) + groups
            catalog['dynamic_gallery_loaded'] = True
            candidates = catalog_candidates(paper)
        except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
            logging.info('网站动态图片未能加载 %s: %s', aid, type(exc).__name__)
    if not candidates:
        return {'status': 'not_found', 'reason': 'arXivDaily 配图中未找到明确的模型框架图。', 'source_url': source}
    failures = []
    for group_index, selected in enumerate(candidates, 1):
        paths, pixels, urls = [], [], []
        try:
            for index, item in enumerate(selected['images'], 1):
                destination = Path(output_dir) / 'assets' / f'{aid}-daily-{group_index}-{index}.png'
                size = save_image(fetcher.get(item['url']), destination)
                paths.append('assets/' + destination.name)
                pixels.append(list(size))
                urls.append(item['url'])
            return {'status': 'available', 'path': paths[0], 'paths': paths,
                    'caption': selected['full_caption'], 'number': selected['label'],
                    'source_url': source + '#paper-figures', 'original_url': selected.get('original', ''),
                    'image_urls': urls, 'method': 'arxivdaily_catalog', 'pixels': pixels,
                    'catalog_complete': paper.get('figure_catalog', {}).get('complete', False),
                    'selection_score': selected['score']}
        except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
            failures.append(type(exc).__name__)
    return {'status': 'unavailable', 'reason': 'arXivDaily 已有框架图暂时无法下载，保留网站链接供查阅。',
            'source_url': source, 'errors': failures}


def usable_figure(figure, directory):
    if figure.get('status') != 'available' or not figure.get('source_url') or not figure.get('path'):
        return False
    if misleading_caption(figure.get('caption', '')):
        return False
    paths = figure.get('paths', [figure['path']])
    root = Path(directory).resolve()
    for relative in paths:
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            return False
        try:
            with Image.open(path) as image:
                image.load()
                low, high = image.convert('L').getextrema()
                if high - low < 10:
                    return False
        except (OSError, ValueError, Image.DecompressionBombError):
            return False
    return bool(paths)


def select_illustrated(data, directory, target):
    selected = []
    for paper in data['papers']:
        if usable_figure(paper.get('framework_figure', {}), directory):
            selected.append(paper)
            if len(selected) == target:
                break
    if not selected:
        raise RuntimeError('本周没有符合条件且有框架图的论文，暂停发布空周报。')
    data.update(papers=selected, figures_enabled=True, selection_target=target,
                figure_counts={'available': len(selected)})
    logging.info('最终精选 %s 篇，每篇均有框架图', len(selected))


def enrich_figures(data, output_dir, cache_dir, target=None):
    from pdf_framework import extract_pdf_framework

    output_dir, cache_dir = Path(output_dir), Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    fetcher = ArxivFetcher(cache_dir / 'requests')
    counts = {}
    usable_count = 0
    for index, paper in enumerate(data['papers'], 1):
        aid = paper['arxiv_id']
        logging.info('读取网站框架图 %s/%s: %s', index, len(data['papers']), aid)
        signature = hashlib.sha256(json.dumps(paper.get('figure_catalog', {}), sort_keys=True).encode()).hexdigest()
        record = cache_dir / (aid + '.json')
        result = None
        if record.exists() and time.time()-record.stat().st_mtime < 86400:
            cached = json.loads(record.read_text(encoding='utf-8'))
            if (cached.get('extractor_version') == EXTRACTOR_VERSION and cached.get('catalog_signature') == signature
                and (cached.get('status') != 'available' or usable_figure(cached, output_dir))):
                result = cached
        if result is None:
            result = extract_framework(paper, fetcher, output_dir)
            if result['status'] != 'available':
                result = extract_pdf_framework(paper, fetcher, output_dir)
            result.update(extractor_version=EXTRACTOR_VERSION, catalog_signature=signature)
            record.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        paper['framework_figure'] = result
        counts[result['status']] = counts.get(result['status'], 0) + 1
        logging.info('框架图结果 %s: %s (%s)', aid, result['status'], result.get('method', '-'))
        if target and usable_figure(result, output_dir):
            usable_count += 1
            if usable_count == target:
                break
    data.update(figures_enabled=True, figure_counts=counts, figure_source='arxivdaily_then_pdf',
                figures_generated_at=datetime.now(timezone.utc).isoformat())
    logging.info('框架图统计：%s', counts)
    return data
