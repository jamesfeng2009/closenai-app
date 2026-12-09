// Jest 用：react-native 包是 ESM，ts-jest 不转换 node_modules 里的 js。
// 现有测试都是纯逻辑测试，只需要 Platform.OS / Platform.select 两个 API。
module.exports = {
  Platform: {
    OS: 'ios',
    select: (spec) => (spec && (spec.ios ?? spec.default)) || undefined,
  },
};
