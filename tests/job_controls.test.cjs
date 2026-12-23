// Execute the shipped script and exercise the same delegated clicks as the UI.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');
const script = new vm.Script(fs.readFileSync(
  path.join(__dirname, '../src/textbook_scanner/static/app.js'), 'utf8'
), {filename: 'app.js'});

for (const kind of ['process', 'compare']) {
  test(`${kind} saves dirty options and calibration before submitting`, async () => {
    const handlers = {};
    const requests = [];
    const options = {addEventListener(event, fn) { handlers[event] = fn; }};
    const calibration = {action: '/calibration', querySelector: () => ({files: ['photo']})};
    const document = {
      getElementById: id => id === 'comparison-pages' ? {value: '2, 4', setCustomValidity() {}} : null,
      querySelector: selector => ({'.settings-form': options, '.calibration-upload': calibration})[selector],
      querySelectorAll: () => [],
      addEventListener(event, fn) { handlers[event] = fn; },
    };
    script.runInNewContext({
      document, window: {addEventListener() {}, setTimeout() {}},
      FormData: class { constructor(form) { this.form = form; } },
      async fetch(url, request) {
        requests.push([url, request.body]);
        return {ok: true, url, headers: {get: () => 'application/json'},
          json: async () => ({job_id: 'job', status: 'done'})};
      },
    });
    handlers.input();
    const button = {dataset: {jobKind: kind, projectId: '7'}};
    handlers.click({target: {closest: s => s === '[data-job-kind]' ? button : null}});
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(requests.map(([url]) => url), [
      '/projects/7/settings?ajax=1', '/calibration',
      kind === 'compare' ? '/api/projects/7/compare' : '/projects/7/jobs/process',
      '/api/jobs/job',
    ]);
    assert.equal(requests[0][1].form, options);
    assert.equal(requests[1][1].form, calibration);
    if (kind === 'compare') assert.deepEqual(JSON.parse(requests[2][1]), {pages: [2, 4]});
  });
}
