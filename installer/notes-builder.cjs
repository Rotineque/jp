// electron-builder config for JP Notes: Yogurt's own, with JP's identity, no updater, and no NVIDIA CUDA builds.
// CUDA is left out because it is half a gigabyte under NVIDIA's own licence; NVIDIA cards run the Vulkan build instead.
const { readFileSync } = require('node:fs')
const { join } = require('node:path')
const app = process.cwd()
const yaml = require(require.resolve('js-yaml', { paths: [require.resolve('electron-builder', { paths: [app] })] }))
const c = yaml.load(readFileSync(join(app, 'electron-builder.yml'), 'utf8'))

module.exports = {
  ...c,
  appId: 'jp-desktop.notes',
  productName: 'JP Notes',
  copyright: 'Modified version of Yogurt, © 2026 Frigade (MIT)',
  publish: null,
  // yogurtPreview: upstream's switch for builds that must never look for updates (they would replace this with Yogurt)
  extraMetadata: { name: 'jp-notes', productName: 'JP Notes', yogurtPreview: true },
  win: {
    ...c.win,
    files: [...c.win.files, '!**/node_modules/@node-llama-cpp/win-x64-cuda*/**', '!**/node_modules/node-llama-cpp/llama/gitRelease.bundle'],
    target: [{ target: 'dir', arch: ['x64'] }],
    signExts: undefined,
  },
}
