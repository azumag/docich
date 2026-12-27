// TwiCa overlay proxy のブラウザ側 ESM 入口。
// 実装正本は lib/twica_overlay_proxy.cjs。重複実装がずれないよう、ここでは再輸出だけを行う。
export {
  rewriteTwicaOverlayUrl,
  startTwicaOverlayProxy,
} from '../lib/twica_overlay_proxy.cjs';
