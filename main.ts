// Cakra Low-Vol Momentum — sandbox entrypoint (predicted-crypto-race-02)
//
// The make.fun sandbox runs this file with no network access and no
// secrets. Its only job is to publish the predicted.gg bind receipt:
// copy PREDICTED.json from the bot directory into the output directory
// so the grader can verify the race binding. The live paper-trading
// bot itself lives in python/main.py and runs outside the sandbox.
//
// Directory overrides (useful for local checks):
//   MAKEFUN_BOT_DIR     source directory, default /bot
//   MAKEFUN_OUTPUT_DIR  destination directory, default /output

import { copyFileSync, existsSync, mkdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

const botDir: string = process.env.MAKEFUN_BOT_DIR ?? "/bot";
const outputDir: string = process.env.MAKEFUN_OUTPUT_DIR ?? "/output";
const receiptName = "PREDICTED.json";

function fail(message: string): never {
  console.error(`[cakra] error: ${message}`);
  process.exit(1);
}

function main(): void {
  const source = join(botDir, receiptName);
  const destination = join(outputDir, receiptName);

  if (!existsSync(source)) {
    fail(`bind receipt not found at ${source}`);
  }

  // The output directory may not exist yet on a fresh sandbox run.
  mkdirSync(outputDir, { recursive: true });

  try {
    copyFileSync(source, destination);
  } catch (err) {
    const reason = err instanceof Error ? err.message : String(err);
    fail(`could not copy ${source} to ${destination}: ${reason}`);
  }

  const bytes = statSync(destination).size;
  if (bytes === 0) {
    fail(`${receiptName} copied but is empty at ${destination}`);
  }
  console.log(
    `[cakra] ${receiptName} copied: ${resolve(source)} -> ${resolve(destination)} (${bytes} bytes)`,
  );
  console.log("[cakra] sandbox entrypoint done; live bot is python/main.py");
}

main();
