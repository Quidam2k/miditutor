import type { ForgeConfig } from '@electron-forge/shared-types';
import { MakerSquirrel } from '@electron-forge/maker-squirrel';
import { MakerZIP } from '@electron-forge/maker-zip';
import { MakerDeb } from '@electron-forge/maker-deb';
import { MakerRpm } from '@electron-forge/maker-rpm';
import { VitePlugin } from '@electron-forge/plugin-vite';
import { FusesPlugin } from '@electron-forge/plugin-fuses';
import { FuseV1Options, FuseVersion } from '@electron/fuses';
import { execSync } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';

// The take recorder's ffmpeg (#9574) ships beside app.asar (Resources/ffmpeg),
// since a binary inside the asar cannot be executed. npm installs the build
// for the platform doing the packaging.
const ffmpegBinary = `node_modules/ffmpeg-static/${process.platform === 'win32' ? 'ffmpeg.exe' : 'ffmpeg'}`;

// #9100: which build this is (Resources/build-info.json). The Update button offers a staged build
// only when its commit differs and it was built later; deploy_pinocchio.sh --stage and
// deploy_athena.py ready copy the staged app's file into their stamp.
const buildInfo = 'out/build-info.json';

const config: ForgeConfig = {
  packagerConfig: {
    asar: true,
    extraResource: [ffmpegBinary, buildInfo],
  },
  // No native modules are needed at runtime. OSMD pulls in 'gl' (headless image
  // export only), which fails to build for Electron, so skip rebuilding it.
  rebuildConfig: { onlyModules: [] },
  hooks: {
    prePackage: async () => {
      const git = (args: string) => execSync(`git ${args}`, { encoding: 'utf8' }).trim();
      const builtAt = new Date().toISOString();
      // Local edits make a different build of the same commit: give it its own sha, so it can be offered.
      const dirty = git('status --porcelain --untracked-files=no') !== '';
      const sha = git('rev-parse HEAD') + (dirty ? `-dirty-${builtAt}` : '');
      mkdirSync('out', { recursive: true });
      writeFileSync(buildInfo, JSON.stringify({ sha, builtAt, commitAt: git('log -1 --format=%cI') }));
    },
  },
  makers: [
    new MakerSquirrel({}),
    new MakerZIP({}, ['darwin']),
    new MakerRpm({}),
    new MakerDeb({}),
  ],
  plugins: [
    new VitePlugin({
      // `build` can specify multiple entry builds, which can be Main process, Preload scripts, Worker process, etc.
      // If you are familiar with Vite configuration, it will look really familiar.
      build: [
        {
          // `entry` is just an alias for `build.lib.entry` in the corresponding file of `config`.
          entry: 'src/main.ts',
          config: 'vite.main.config.ts',
          target: 'main',
        },
        {
          entry: 'src/preload.ts',
          config: 'vite.preload.config.ts',
          target: 'preload',
        },
      ],
      renderer: [
        {
          name: 'main_window',
          config: 'vite.renderer.config.ts',
        },
      ],
    }),
    // Fuses are used to enable/disable various Electron functionality
    // at package time, before code signing the application
    new FusesPlugin({
      version: FuseVersion.V1,
      [FuseV1Options.RunAsNode]: false,
      [FuseV1Options.EnableCookieEncryption]: true,
      [FuseV1Options.EnableNodeOptionsEnvironmentVariable]: false,
      [FuseV1Options.EnableNodeCliInspectArguments]: false,
      [FuseV1Options.EnableEmbeddedAsarIntegrityValidation]: true,
      [FuseV1Options.OnlyLoadAppFromAsar]: true,
    }),
  ],
};

export default config;
