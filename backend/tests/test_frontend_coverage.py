import io
import json
import zipfile

import pytest

from integrations.github.test_artifacts import parse_archive


def make_archive(document, name='coverage-summary.json'):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as z:
        z.writestr(name, json.dumps(document))
    return output.getvalue()


def summary(total=205, covered=29):
    return {'total': {'lines': {'total': total, 'covered': covered, 'skipped': 0}},
            'frontend/src/App.tsx': {'lines': {'total': 176, 'covered': 0, 'skipped': 0}},
            'frontend/src/algorithms.ts': {'lines': {'total': 29, 'covered': 29, 'skipped': 0}}}


def test_frontend_coverage_uses_measured_line_counts():
    _, coverage = parse_archive(make_archive(summary()))
    assert coverage is not None
    assert coverage['covered_lines'] == 29
    assert coverage['statement_lines'] == 205
    assert coverage['coverage_percentage'] == pytest.approx(100 * 29 / 205)
    assert coverage['_file_counts'] == [
        {'path': 'frontend/src/App.tsx', 'covered': 0, 'statements': 176},
        {'path': 'frontend/src/algorithms.ts', 'covered': 29, 'statements': 29},
    ]


@pytest.mark.parametrize('document', [summary(206), summary(205, 30), [], {'total': {'lines': {'total': 0, 'covered': 0}}}])
def test_frontend_invalid_summary_rejected(document):
    with pytest.raises(ValueError):
        parse_archive(make_archive(document))


@pytest.mark.parametrize('path', ['../outside.ts', '/host/file.ts', 'C:/host/file.ts', 'frontend\\src\\app.ts', 'frontend/./src/App.tsx'])
def test_frontend_unsafe_path_rejected(path):
    document = summary()
    document[path] = document.pop('frontend/src/App.tsx')
    with pytest.raises(ValueError):
        parse_archive(make_archive(document))


def test_python_coverage_still_accepted():
    _, coverage = parse_archive(make_archive({'totals': {'covered_lines': 3, 'num_statements': 4}, 'files': {'a.py': {'summary': {'covered_lines': 3, 'num_statements': 4}}}}, 'coverage.json'))
    assert coverage['coverage_percentage'] == 75
