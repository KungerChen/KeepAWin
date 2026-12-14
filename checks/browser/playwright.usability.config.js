import base from './playwright.config.js'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { randomUUID } from 'node:crypto'

// Playwright reloads the config in workers. Keep their screenshots under this run.
if (process.env.TEST_WORKER_INDEX === undefined) process.env.KEEP_USABILITY_ID = randomUUID()
const work = path.join(tmpdir(), 'keepawin-usability-' + process.env.KEEP_USABILITY_ID)
const baseURL = 'http://127.0.0.1:19121'
const phone = 'http://127.0.0.1:19122'

export default {
  ...base,
  testMatch: '**/usability.flow.js',
  outputDir: path.join(work, 'results'),
  use: { ...base.use, baseURL, viewport: { width: 360, height: 740 },
    timezoneId: 'America/Los_Angeles', serviceWorkers: 'block' },
  webServer: {
    ...base.webServer, url: baseURL + '/api/session',
    command: '".venv\\Scripts\\python.exe" -B -m keepawin --tour --port 19121 --mobile-port 19122' +
      ' --mobile-origin ' + phone + ' --no-open --data-dir "' + path.join(work, 'tour') + '"',
    env: { HF_HUB_OFFLINE: '1', PYTHONUTF8: '1' },
  },
}
