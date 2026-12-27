// TwiCa legacy owner のブラウザ側 ESM 入口。
// 実装正本は lib/twica_legacy_owner.cjs。重複実装がずれないよう、ここでは再輸出だけを行う。
export {
  DEFAULT_TWICA_STATE_DIR,
  installTwicaLegacyOwner,
  readLegacyPolicy,
  reconcileLegacyFrame,
} from '../lib/twica_legacy_owner.cjs';
