/**
 * Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0 OR Commercial-License
 */
import { ChildProcess } from 'child_process';

export const packageName: 'amv-bitnet';
export const moduleName: 'amv_bitnet';

/** Starts the Python command line (python3 -m amv_bitnet) with these arguments; needs `pip install amv-bitnet`. */
export function runCli(args?: string[]): ChildProcess;
