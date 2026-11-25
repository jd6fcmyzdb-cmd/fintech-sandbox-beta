// https://docs.expo.dev/guides/using-eslint/
const { defineConfig } = require('eslint/config');
const expoConfig = require("eslint-config-expo/flat");

module.exports = defineConfig([
  expoConfig,
  {
    // The standalone marketing site is a separate static HTML project, not Expo source.
    ignores: ["dist/*", ".venv/*", "marketing-site/**"],
  }
]);
