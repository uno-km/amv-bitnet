/**
 * Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0 OR Commercial-License
 */
/**
 * amv-bitnet - JavaScript / TypeScript API Bridge
 */
const { spawn } = require('child_process');

// One assignment per name: Node finds the names for ESM `import { ... }` by reading these lines.
exports.packageName = 'amv-bitnet';
exports.moduleName = 'amv_bitnet';
exports.runCli = function runCli(args = []) {
  const pythonBin = process.env.PYTHON || 'python3';
  return spawn(pythonBin, ['-m', 'amv_bitnet', ...args], {
    stdio: 'inherit',
    env: process.env
  });
};
