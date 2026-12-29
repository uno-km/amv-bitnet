// Named ES module imports see the exports of the package.
import assert from 'assert';
import { packageName, moduleName, runCli } from '../index.js';

assert.strictEqual(packageName, 'amv-bitnet');
assert.strictEqual(moduleName, 'amv_bitnet');
assert.strictEqual(typeof runCli, 'function');
console.log('ESM named imports: OK');
