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
        for paper in data['papers']:
            assert data['start'] <= paper['date'] <= data['end'], paper['arxiv_id']
            title, summary, abstract = [compact(paper[k]) for k in ('title', 'ai_summary', 'abstract_zh')]
            assert title and summary and abstract, paper['arxiv_id']
            start = text.index(title, previous_end)
            summary_start = text.index(summary, start + len(title))
            abstract_start = text.index(abstract, summary_start + len(summary))
            previous_end = abstract_start + len(abstract)
            assert paper['url'] in links, paper['arxiv_id'] + ' missing link'
        result = f'{data["start"]} 至 {data["end"]}：{len(ids)} 篇，{len(reader.pages)} 页；内容和链接检查通过。'
        print(result)
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as out:
                out.write(result + '\n')


if __name__ == '__main__':
    verify(Path(sys.argv[1]) if len(sys.argv) > 1 else Path('reports'))
