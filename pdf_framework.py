"""Find and crop a framework figure from the paper PDF when the gallery has none."""
from pathlib import Path
import re
from urllib.error import HTTPError, URLError

import pymupdf as fitz

from paper_figures import caption_score, describes_model_flow, figure_number, save_image


def framework_score(caption, model_name):
    subject = re.sub(r'^\s*(?:Figure|Fig\.?)\s*\d+\s*[:.]\s*', '', caption, flags=re.I)
    opening = re.split(r'[.!?]\s+', subject, maxsplit=1)[0]
    if re.search(r'\b(?:survey|taxonomy|benchmark|decision flowchart|standard .* pipeline|'
                 r'synthetic .* pipeline|component dominance|results|comparison|motivation|ablation)\b', opening, re.I):
        return 0
    if describes_model_flow(opening, model_name):
        return caption_score(caption, model_name)
    if re.match(r'^(?:the )?(?:overall |proposed )?(?:model |method |system )?(?:architecture|framework)\b', opening, re.I):
        return 20 + caption_score(caption, model_name)
    if re.match(r'^(?:the )?(?:overall |proposed )?(?:model|method) overview\b', opening, re.I):
        return 20 + caption_score(caption, model_name)
    overview = re.match(r'^(?:[Tt]he )?[Oo]verview of (?:the )?([\w-]+)', opening)
    if overview and (sum(ch.isupper() for ch in overview[1]) >= 2
                     or (model_name and overview[1].casefold() == model_name.casefold())):
        return max(20, caption_score(caption, model_name))
    if model_name and re.match(re.escape(model_name) + r'\s+(?:architecture|framework)\b', opening, re.I):
        return 25 + caption_score(caption, model_name)
    if re.search(r'\b(?:architecture|framework|model structure)\b', opening, re.I):
        return caption_score(caption, model_name)
    if re.search(r'\balternates .{0,80}mixing blocks\b', opening, re.I):
        return 20
    return 0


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
                score = framework_score(caption, model_name)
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
                  and 60 < r.y1 <= caption_rect.y0 + 8 and region.intersects(r)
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
    # Ignore a running title above a page-wide rule joined to the diagram.
    if top < 75:
        for drawing in page.get_drawings():
            rule = drawing['rect']
            if top <= rule.y0 < 75 and rule.width > page.rect.width * .7 and rule.height < 1.5:
                if any(top <= row['bbox'][1] < rule.y0 and row['bbox'][3] <= rule.y0
                       and row['bbox'][2] - row['bbox'][0] > page.rect.width * .4 for row in text_lines):
                    top = rule.y1 + 1
    # Paragraph lines just above a diagram can fall inside generous graphic bounds.
    for line in text_lines:
        rect = fitz.Rect(line['bbox'])
        text = ''.join(span['text'] for span in line.get('spans', []))
        heading = re.match(r'^\s*[A-Z]\.\s+[A-Z][a-z]+ ', text) and rect.y1 <= original.y0
        if heading and rect.x0 < right and rect.x1 > left and top - 15 <= rect.y0 < top + 25:
            top = max(top, rect.y1 + 1)
        elif len(text) >= 75 and rect.width > (right-left)*.6 and top <= rect.y0 < top+50:
            top = max(top, rect.y1+4)
    return fitz.Rect(max(left, boundary.x0-9), top,
                     min(right, boundary.x1+9), min(caption_rect.y0-2, boundary.y1+10))


def extract_pdf_framework(paper, fetcher, output_dir):
    aid = paper['arxiv_id']
    pdf_url = 'https://arxiv.org/pdf/' + aid
    model_name = paper['title'].split(':', 1)[0].strip() if ':' in paper['title'] else ''
    if len(model_name) > 45:
        model_name = ''
    try:
        with fitz.open(stream=fetcher.get(pdf_url), filetype='pdf') as document:
            version = re.search(r'arXiv:\s*' + re.escape(aid) + r'(v\d+)', document[0].get_text(), re.I)
            if version and not re.search(r'v\d+$', aid):
                pdf_url += version[1]
            for selected in pdf_candidates(document, model_name):
                page = document[selected['page']]
                clip = figure_clip(page, selected['caption_rect'])
                if not clip or clip.is_empty or clip.width < 110 or clip.height < 45:
                    continue
                raw = page.get_pixmap(matrix=fitz.Matrix(2.8, 2.8), clip=clip, alpha=False).tobytes('png')
                destination = Path(output_dir) / 'assets' / (aid + '-framework-pdf.png')
                size = save_image(raw, destination)
                page_number = page.number + 1
                return {'status': 'available', 'path': 'assets/' + destination.name,
                        'caption': selected['caption'], 'number': selected['number'],
                        'source_url': f'{pdf_url}#page={page_number}', 'page': page_number,
                        'method': 'paper_pdf_crop', 'pixels': list(size), 'clip': list(clip)}
    except (HTTPError, URLError, TimeoutError, ValueError, OSError, fitz.FileDataError, fitz.EmptyFileError):
        return {'status': 'unavailable', 'reason': '网页缺图，暂未能从论文原文 PDF 提取。', 'source_url': pdf_url}
    return {'status': 'not_found', 'reason': '网页和论文原文 PDF 中均未识别到明确的模型框架图。', 'source_url': pdf_url}
