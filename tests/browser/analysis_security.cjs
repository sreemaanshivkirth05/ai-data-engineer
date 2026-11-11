// Offline Chromium regression: execute the actual page renderer and click its actions.
// Requires Playwright and a Chromium installation; no application server or model is used.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

(async () => {
  const template = fs.readFileSync(path.join(__dirname, '../../templates/analyst.html'), 'utf8');
  const script = template.slice(template.lastIndexOf('<script>') + 8, template.lastIndexOf('</script>'))
    .replace(/const PRELOADED_DATASET = .*;/, 'const PRELOADED_DATASET = null;');
  const browser = await chromium.launch({
    headless: true,
    ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}),
  });
  try {
    const page = await browser.newPage();
    await page.route('**/*', route => route.abort());
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.setContent('<div id="results"></div><textarea id="question"></textarea>');
    await page.addScriptTag({content: `
      window.chartOptions = [];
      window.echarts = {init() { return {setOption(option) { chartOptions.push(option); }, resize() {}}; }};
    `});
    await page.addScriptTag({content: script});
    const result = await page.evaluate(async () => {
      const payload = '<img src=x onerror="window.securityExecuted=true">';
      const followup = "O'Brien <svg onload='window.securityExecuted=true'> & partners";
      const meta = {name: payload, path: "datasets/O'Brien.csv", source: 'synthetic'};
      displayResults({question: payload, direct_answer: payload,
        active_dataset: meta, follow_up_questions: [followup],
        charts: [
          {title: payload, description: payload, primary: true,
           option: {tooltip: {trigger: 'axis', renderMode: 'html'},
             xAxis: {axisLabel: {formatter: {function: 'function(value){ return truncateLabel(value, 14); }'}}},
             series: [{type: 'bar', data: [11, 22]}]}},
          {title: payload, description: payload, option: {series: [{type: 'line', data: [3, 4]}]}}
        ]}, 1);
      reviveOption({function: '(window.securityExecuted=true, function(){})'});
      await new Promise(resolve => setTimeout(resolve, 50));
      window.receivedFollowup = null;
      window.receivedDataset = null;
      window.receivedArchitecture = null;
      runFollowUp = value => { window.receivedFollowup = value; };
      setSharedFromResult = value => { window.receivedDataset = value; };
      setSharedAndOpenArchitecture = value => { window.receivedArchitecture = value; };
      document.querySelector('[data-followup]').click();
      document.querySelector('[data-workspace-action="setSharedFromResult"]').click();
      document.querySelector('[data-workspace-action="setSharedAndOpenArchitecture"]').click();
      return {
        executed: !!window.securityExecuted,
        injectedNodes: document.querySelectorAll('#results img, #results svg').length,
        visibleText: document.querySelector('.executive-answer').textContent,
        followup: window.receivedFollowup, expectedFollowup: followup,
        dataset: window.receivedDataset, architecture: window.receivedArchitecture, expectedDataset: meta,
        chartData: chartOptions.map(option => option.series[0].data),
        tooltipMode: chartOptions[0].tooltip.renderMode,
        formatter: chartOptions[0].xAxis.axisLabel.formatter('abcdefghijklmnop'),
      };
    });
    assert.equal(result.executed, false);
    assert.equal(result.injectedNodes, 0);
    assert.match(result.visibleText, /^<img/);
    assert.equal(result.followup, result.expectedFollowup);
    assert.deepEqual(result.dataset, result.expectedDataset);
    assert.deepEqual(result.architecture, result.expectedDataset);
    assert.deepEqual(result.chartData, [[11, 22], [3, 4]]);
    assert.equal(result.tooltipMode, 'richText');
    assert.equal(result.formatter, 'abcdefghijklm...');
    assert.deepEqual(errors, []);
    console.log('PASS: inert chart text, blocked code, chart mounting, formatters, follow-ups and workspace actions');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
