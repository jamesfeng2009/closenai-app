// Jest 用：expo-application 是 ESM 包，ts-jest 不转换 node_modules 里的 js。
// 测试只关心事件里带上了 app_version 字段，不关心真实原生版本号。
module.exports = {
  nativeApplicationVersion: '0.1.0',
  applicationVersion: '0.1.0',
};
