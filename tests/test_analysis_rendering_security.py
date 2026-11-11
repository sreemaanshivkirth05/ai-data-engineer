"""Offline regression tests for the actual analysis-page JavaScript (requires Node)."""
import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AnalysisRenderingSecurityTests(unittest.TestCase):
    def javascript(self, expression):
        script = r"""
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
let script = source.slice(source.lastIndexOf('<script>') + 8, source.lastIndexOf('</script>'));
script = script.replace(/const PRELOADED_DATASET = .*;/, 'const PRELOADED_DATASET = null;');
const context = {window: {addEventListener() {}}, console, setTimeout, clearTimeout};
vm.createContext(context);
vm.runInContext(script, context);
console.log(JSON.stringify(vm.runInContext(process.argv[2], context)));
"""
        result = subprocess.run(
            ['node', '-e', script, str(ROOT / 'templates/analyst.html'), expression],
            capture_output=True, text=True, check=True,
        )
        return json.loads(result.stdout)

    def assert_inert(self, html):
        self.assertNotIn('<img', html.lower())
        self.assertNotIn('<svg', html.lower())
        self.assertIn('&lt;', html)

    def test_chart_titles_descriptions_and_roles_are_text(self):
        payload = '<img src=x onerror="globalThis.securityExecuted=true">'
        for renderer in ('renderMainChart', 'renderSupportingCharts'):
            with self.subTest(renderer=renderer):
                chart = dict(title=payload, description=payload, role=payload)
                self.assert_inert(self.javascript(
                    f"{renderer}({json.dumps(chart) if renderer == 'renderMainChart' else '[' + json.dumps(chart) + ']'}, 'test')"
                ))

    def test_result_text_and_metadata_are_inert(self):
        p = '<svg onload="globalThis.securityExecuted=true">'
        data = {
            'question': p, 'direct_answer': p, 'executive_summary': p,
            'target': p, 'intent': p, 'question_goal': p,
            'active_dataset': {'name': p, 'path': "a'b.csv", 'source': p},
            'top_insights': [{'title': p, 'value': p, 'detail': p, 'type': p}],
            'business_impact': [p], 'recommended_actions': [p],
            'risks_or_limitations': [p],
            'narrative': {'title': p, 'summary': p, 'paragraphs': [p]},
            'story': {'title': p, 'headline': p, 'key_points': [p]},
            'dataset_loader': {'format': p, 'warnings': [p], 'metadata': {p: p}},
            'planner_review': {'confidence': p, 'review_summary': p, 'issues': [p]},
        }
        self.assert_inert(self.javascript(f'buildFinalResultHtml({json.dumps(data)}, 1)'))

    def test_followups_and_dataset_metadata_are_not_inline_code(self):
        p = "O'Brien </button><img src=x onerror=alert(1)>"
        for expression in [
            f"buildFollowUpSection({json.dumps({'follow_up_questions': [p]})}, 'test')",
            f"buildCrossWorkspaceNextStep({json.dumps({'active_dataset': {'name': p, 'path': p}})})",
        ]:
            html = self.javascript(expression)
            self.assert_inert(html)
            self.assertNotIn("onclick='runFollowUp(", html)
            self.assertNotIn("onclick='setSharedFromResult(", html)

    def test_chart_options_cannot_execute_serialized_functions(self):
        self.assertTrue(self.javascript(r"""(() => {
            globalThis.securityExecuted = false;
            reviveOption({formatter: {function: '(globalThis.securityExecuted=true, function(){})'}});
            return !globalThis.securityExecuted;
        })()"""))

    def test_existing_axis_formatters_keep_working(self):
        self.assertEqual(self.javascript(r"""(() => {
            const compact = reviveOption({function: 'function(value){ return compactAxis(value); }'});
            const truncate = reviveOption({function: 'function(value){ return truncateLabel(value, 14); }'});
            return [compact(1500), truncate('abcdefghijklmnop')];
        })()"""), ['1.5K', 'abcdefghijklm...'])

    def test_tooltips_use_text_and_options_keep_numeric_data(self):
        self.assertEqual(self.javascript(r"""(() => {
            const input = {tooltip: {trigger: 'axis', renderMode: 'html'},
                           series: [{type: 'bar', data: [1, 2]}]};
            const output = reviveOption(input);
            return [output.tooltip.renderMode, output.series[0].data,
                    input.tooltip.renderMode];
        })()"""), ['richText', [1, 2], 'html'])


if __name__ == '__main__':
    unittest.main()
