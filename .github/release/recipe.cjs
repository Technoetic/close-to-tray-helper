'use strict';

// What is special to this repository. release.cjs does the rest. See docs/releasing.md.
const zipVersion = text => text.match(/close-to-tray-helper-(\d+\.\d+\.\d+)-windows\.zip/)?.[1];

module.exports = {
  branch: 'main',
  // No manifest states the version here. ci.yml builds the ZIP by its number, so a new version always changes it.
  versionFile: '.github/workflows/ci.yml',
  readVersion: text => text.match(/build_release_zip\.py --version v(\S+)/)?.[1],
  versions: read => ({
    'ZIP name in ci.yml': zipVersion(read('.github/workflows/ci.yml')),
    'ZIP name in README.md': zipVersion(read('README.md')),
    'ZIP name in README.ko.md': zipVersion(read('README.ko.md')),
  }),
  checks: [{ workflow: 'ci.yml' }],
  wait: 40,
  titleInBody: false,
  assets: v => [`close-to-tray-helper-${v}-windows.zip`, 'SHA256SUMS.txt'],
  build({ out, version, run }) {
    run('python3', ['-B', 'tools/build_release_zip.py', '--version', `v${version}`, '--out', out], { SOURCE_DATE_EPOCH: undefined });
  },
  baseline: { tag: 'v0.4.1' },
};
