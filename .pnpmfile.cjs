// typescript-eslint 8.x and openapi-typescript 7.x need the classic TypeScript JS API, which
// TypeScript 7 (the native compiler) no longer ships. The project type-checks and builds with TS 7;
// only these tools get a private TypeScript 6.0 copy. Remove once they support TS 7 (ADR 0003).
const CLASSIC_TS = "6.0.3";
const NEEDS_CLASSIC_TS = /^(@typescript-eslint\/|typescript-eslint$|ts-api-utils$|openapi-typescript$)/;

function readPackage(pkg) {
  if (NEEDS_CLASSIC_TS.test(pkg.name) && pkg.peerDependencies?.typescript) {
    delete pkg.peerDependencies.typescript;
    if (pkg.peerDependenciesMeta) delete pkg.peerDependenciesMeta.typescript;
    pkg.dependencies = { ...pkg.dependencies, typescript: CLASSIC_TS };
  }
  return pkg;
}

module.exports = { hooks: { readPackage } };
