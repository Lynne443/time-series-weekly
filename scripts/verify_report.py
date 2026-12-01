"""Check the actual PDF against its matching source JSON before publishing."""
import json
import os
from pathlib import Path
import re
import sys
from pypdf import PdfReader


def compact(value):
    return re.sub(r'\s+', '', value)


def verify(directory):
    files = sorted(directory.glob('*.json'))
    if not files:
        raise RuntimeError('No report JSON files found')
    for source in files:
        data = json.loads(source.read_text(encoding='utf-8'))
        reader = PdfReader(source.with_suffix('.pdf'))
        pages = [re.sub(r'arXivDaily\s*\|\s*time series forecasting\s*\d+\s*', '', p.extract_text()) for p in reader.pages]
        text = compact('\n'.join(pages))
        assert '\x00' not in text, 'PDF contains missing glyphs'
        ids = [p['arxiv_id'] for p in data['papers']]
        assert len(ids) == len(set(ids)), 'Duplicate arXiv IDs'
        links = {str(a.get_object().get('/A', {}).get('/URI', '')) for page in reader.pages for a in page.get('/Annots', [])}
        previous_end = 0
        figure_count = 0
        expected_images = 0
        for paper in data['papers']:
            assert data['start'] <= paper['date'] <= data['end'], paper['arxiv_id']
            title, summary, abstract = [compact(paper[k]) for k in ('title', 'ai_summary', 'abstract_zh')]
            assert title and summary and abstract, paper['arxiv_id']
            start = text.index(title, previous_end)
            summary_start = text.index(summary, start + len(title))
            abstract_start = text.index(abstract, summary_start + len(summary))
            previous_end = abstract_start + len(abstract)
            assert paper['url'] in links, paper['arxiv_id'] + ' missing link'
            if data.get('figures_enabled'):
                figure = paper.get('framework_figure', {})
                assert figure.get('status') in ('available', 'not_found', 'unavailable'), paper['arxiv_id'] + ' missing figure status'
                if figure['status'] == 'available':
                    paths = figure.get('paths', [figure['path']])
                    for image_path in paths:
                        path = (directory / image_path).resolve()
                        assert path.is_relative_to(directory.resolve()) and path.is_file(), paper['arxiv_id'] + ' missing image file'
                    expected_images += len(paths)
                    method = figure.get('method')
                    assert method in ('arxivdaily_catalog', 'paper_pdf_manual', 'paper_pdf_crop'), 'Unknown image source'
                    if method in ('paper_pdf_manual', 'paper_pdf_crop'):
                        assert figure['page'] > 0 and figure['source_url'].endswith(f'#page={figure["page"]}')
                    assert figure['source_url'] in links, paper['arxiv_id'] + ' missing figure attribution'
                    figure_count += 1
        if data.get('figures_enabled'):
            image_count = sum(len(page.images) for page in reader.pages)
            assert image_count >= expected_images, 'Some framework figures are missing from the PDF'
            assert figure_count == data['figure_counts'].get('available', 0), 'Figure count mismatch'
        result = f'{data["start"]} 至 {data["end"]}：{len(ids)} 篇，{len(reader.pages)} 页；内容和链接检查通过。'
        if data.get('figures_enabled'):
            result += f' 已附原文框架图 {figure_count} 篇。'
        print(result)
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as out:
                out.write(result + '\n')


if __name__ == '__main__':
    verify(Path(sys.argv[1]) if len(sys.argv) > 1 else Path('reports'))
