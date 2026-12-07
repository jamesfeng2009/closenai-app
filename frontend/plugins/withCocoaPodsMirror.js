/**
 * CocoaPods 源镜像注入（本地构建环境适配）。
 *
 * 背景：官方 trunk 是 CDN (cdn.cocoapods.org)，会 301 到 cdn.jsdelivr.net。
 * 本机代理下 jsdelivr 的 SSL 握手稳定失败，导致 pod install 解析 spec 时
 * 报 "CDN: trunk Repo update failed"。改用清华 TUNA 的 git specs 镜像，
 * 需先执行一次 `pod repo add tuna https://mirrors.tuna.tsinghua.edu.cn/git/CocoaPods/Specs.git`。
 *
 * Podfile 是 expo prebuild 的生成物，手改会在下次 prebuild 时丢失，
 * 因此用 config plugin 在生成后自动注入 source 行。
 */
const { withDangerousMod } = require('@expo/config-plugins');
const fs = require('fs');
const path = require('path');

const MIRROR_URL = 'https://mirrors.tuna.tsinghua.edu.cn/git/CocoaPods/Specs.git';
const SOURCE_LINE = `source '${MIRROR_URL}'\n`;

module.exports = function withCocoaPodsMirror(config) {
  return withDangerousMod(config, [
    'ios',
    async (config) => {
      const podfilePath = path.join(config.modRequest.projectRoot, 'ios', 'Podfile');
      if (!fs.existsSync(podfilePath)) return config;
      const content = fs.readFileSync(podfilePath, 'utf8');
      if (content.includes(MIRROR_URL)) return config;
      fs.writeFileSync(podfilePath, SOURCE_LINE + content, 'utf8');
      console.log(`[withCocoaPodsMirror] injected source: ${MIRROR_URL}`);
      return config;
    },
  ]);
};
