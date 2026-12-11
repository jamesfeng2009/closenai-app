/**
 * Installs the repository-owned XCUITest target into the generated ios/ tree.
 *
 * `frontend/ios/` is intentionally gitignored as an Expo prebuild artifact.
 * Source of truth lives in `frontend/native/`. This plugin is idempotent and
 * only changes the Xcode test configuration and Debug UI-test bundling switch.
 */
const { withDangerousMod } = require('@expo/config-plugins');
const fs = require('fs');
const path = require('path');

const TARGET_NAME = 'ClosenAIUITests';
const APP_TARGET = 'ClosenAI';

function copyNativeSources(projectRoot) {
  const copies = [
    ['native/ClosenAIUITests/ClosenAIUITests.swift', 'ios/ClosenAIUITests/ClosenAIUITests.swift'],
  ];
  for (const [source, destination] of copies) {
    const from = path.join(projectRoot, source);
    const to = path.join(projectRoot, destination);
    fs.mkdirSync(path.dirname(to), { recursive: true });
    if (!fs.existsSync(from)) throw new Error(`[withIOSUITests] Missing ${source}`);
    if (!fs.existsSync(to) || fs.readFileSync(from).compareSync(fs.readFileSync(to)) !== 0) {
      fs.copyFileSync(from, to);
    }
  }
}

function findGroup(project, name) {
  return Object.entries(project.hash.project.objects.PBXGroup)
    .filter(([, value]) => value && value.isa === 'PBXGroup')
    .map(([uuid, value]) => ({ uuid, ...value }))
    .find((group) => group.name === name || group.path === name);
}

function ensureGroup(project, name) {
  const existing = findGroup(project, name);
  if (existing) return existing;
  const uuid = project.generateUuid();
  project.hash.project.objects.PBXGroup[uuid] = {
    isa: 'PBXGroup',
    children: [],
    name,
    sourceTree: '"<group>"',
  };
  const mainGroup = project.getFirstProject().firstProject.mainGroup;
  const root = project.hash.project.objects.PBXGroup[mainGroup];
  root.children.push({ value: uuid, comment: name });
  return { uuid, name, children: [] };
}

function addFile(project, group, relativePath) {
  const filename = path.basename(relativePath);
  const existing = Object.entries(project.hash.project.objects.PBXFileReference)
    .filter(([uuid, ref]) => ref && ref.isa === 'PBXFileReference' &&
      group.children.some((child) => child.value === uuid))
    .find(([, ref]) => ref.path === filename || ref.path === relativePath);
  if (existing) return { uuid: existing[0], fileRef: existing[1] };
  const options = {
    lastKnownFileType: filename.endsWith('.swift') ? 'sourcecode.swift' : 'sourcecode.c.objc',
    defaultEncoding: 4,
  };
  const file = project.addFile(relativePath, group.uuid, options);
  return file;
}

function ensureUITestTarget(project) {
  const existingKey = project.findTargetKey(TARGET_NAME);
  if (existingKey) return { uuid: existingKey };
  const target = project.addTarget(TARGET_NAME, 'unit_test_bundle', TARGET_NAME, 'com.closenai.app.uitests');
  // node-xcode only maps unit_test_bundle; XCUITest uses the UI-testing product type.
  target.pbxNativeTarget.productType = '"com.apple.product-type.bundle.ui-testing"';
  const configurationList = project.hash.project.objects.XCConfigurationList[target.pbxNativeTarget.buildConfigurationList];
  for (const configRef of configurationList.buildConfigurations) {
    const config = project.hash.project.objects.XCBuildConfiguration[configRef.value];
    Object.assign(config.buildSettings, {
      GENERATE_INFOPLIST_FILE: 'YES',
      TEST_TARGET_NAME: APP_TARGET,
      PRODUCT_NAME: '"$(TARGET_NAME)"',
      WRAPPER_EXTENSION: 'xctest',
      SWIFT_VERSION: '5.0',
      TARGETED_DEVICE_FAMILY: '"1,2"',
      CODE_SIGN_STYLE: 'Automatic',
      USES_XCTRUNNER: 'YES',
      LD_RUNPATH_SEARCH_PATHS: '"$(inherited) @executable_path/Frameworks @loader_path/Frameworks"',
    });
    delete config.buildSettings.INFOPLIST_FILE;
    delete config.buildSettings.TEST_HOST;
    delete config.buildSettings.BUNDLE_LOADER;
  }
  const group = ensureGroup(project, TARGET_NAME);
  const file = addFile(project, group, `${TARGET_NAME}/ClosenAIUITests.swift`);
  project.addToPbxBuildFileSection(file);
  project.addBuildPhase([], 'PBXSourcesBuildPhase', 'Sources', target.uuid);
  const sourcesPhase = target.pbxNativeTarget.buildPhases
    .map((phase) => project.hash.project.objects.PBXSourcesBuildPhase[phase.value])
    .find(Boolean);
  sourcesPhase.files.push({ value: file.uuid, comment: 'ClosenAIUITests.swift' });

  const appTargetKey = project.findTargetKey(APP_TARGET) || project.getFirstTarget().uuid;
  const targetUuid = target.uuid || project.findTargetKey(TARGET_NAME);
  if (!appTargetKey || !targetUuid) throw new Error('[withIOSUITests] Missing App or UI-test target UUID');
  // Expo's project may have no dependency/proxy sections at all. node-xcode
  // silently skips writing unless both dictionaries already exist.
  const objects = project.hash.project.objects;
  objects.PBXTargetDependency = objects.PBXTargetDependency || {};
  objects.PBXContainerItemProxy = objects.PBXContainerItemProxy || {};
  // The UI-test target depends on the App, never the other way around.
  project.addTargetDependency(targetUuid, [appTargetKey]);
  project.addTargetAttribute('TestTargetID', appTargetKey, { uuid: targetUuid });
  return { uuid: targetUuid };
}

function ensureUIBundlingPhase(xcodeProjectPath) {
  // PBX shell scripts are serialized on one escaped line. Patch raw text before
  // node-xcode parsing so its escaping cannot make the replacement ambiguous.
  const original = fs.readFileSync(xcodeProjectPath, 'utf8');
  const debugSkip = String.raw`if [[ \"$CONFIGURATION\" = *Debug* ]]; then\n  export SKIP_BUNDLING=1\nfi`;
  const conditional = String.raw`if [[ \"$CONFIGURATION\" = *Debug* && \"$CLOSENAI_UI_TEST_BUNDLING\" != \"1\" ]]; then\n  export SKIP_BUNDLING=1\nfi`;
  if (original.includes(conditional)) return;
  const occurrences = original.split(debugSkip).length - 1;
  if (occurrences !== 1) {
    throw new Error(`[withIOSUITests] Expected one Expo Debug skip-bundling block, found ${occurrences}`);
  }
  fs.writeFileSync(xcodeProjectPath, original.replace(debugSkip, conditional), 'utf8');
}

function ensureSharedScheme(projectRoot, uiTarget) {
  const schemeDir = path.join(
    projectRoot, 'ios', 'ClosenAI.xcodeproj', 'xcshareddata', 'xcschemes');
  const schemePath = path.join(schemeDir, 'ClosenAI.xcscheme');
  if (!fs.existsSync(schemePath)) return; // Expo generates it later/on demand.
  let xml = fs.readFileSync(schemePath, 'utf8');
  if (xml.includes('BlueprintName = "ClosenAIUITests"')) return;
  const reference = `         <TestableReference
            skipped = "NO">
            <BuildableReference
               BuildableIdentifier = "primary"
               BlueprintIdentifier = "${uiTarget.uuid}"
               BuildableName = "ClosenAIUITests.xctest"
               BlueprintName = "ClosenAIUITests"
               ReferencedContainer = "container:ClosenAI.xcodeproj">
            </BuildableReference>
         </TestableReference>
`;
  if (xml.includes('<Testables>\n')) {
    xml = xml.replace('<Testables>\n', `<Testables>\n${reference}`);
  } else {
    xml = xml.replace('   </TestAction>', `      <Testables>\n${reference}      </Testables>\n   </TestAction>`);
  }
  fs.writeFileSync(schemePath, xml, 'utf8');
}

module.exports = function withIOSUITests(config) {
  return withDangerousMod(config, ['ios', async (exportedConfig) => {
    const projectRoot = exportedConfig.modRequest.projectRoot;
    copyNativeSources(projectRoot);
    const xcodeProjectPath = path.join(
      projectRoot, 'ios', 'ClosenAI.xcodeproj', 'project.pbxproj');
    const xcode = require(path.join(projectRoot, 'node_modules/xcode'));
    ensureUIBundlingPhase(xcodeProjectPath);
    const project = xcode.project(xcodeProjectPath);
    project.parseSync();
    const uiTarget = ensureUITestTarget(project);
    fs.writeFileSync(xcodeProjectPath, project.writeSync(), 'utf8');
    ensureSharedScheme(projectRoot, uiTarget);
    return exportedConfig;
  }]);
};
