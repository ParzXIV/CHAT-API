/*
 * Chinese (Simplified) labels for the chat widget.
 *
 * The server bundles every file in this folder in front of widget.js, so adding
 * a language is adding a file like this one, and removing the language is
 * deleting it. See docs/i18n.md. The server side of the language is in
 * app/languages.py.
 */
(function () {
  'use strict';
  var registry = window.__chatWidgetLocales = window.__chatWidgetLocales || {};
  registry.zh = {
    short: '中文',
    labels: {
      open: '在线咨询',
      close: '关闭',
      reset: '新对话',
      switchLanguage: '切换语言',
      placeholder: '输入您的问题…',
      send: '发送',
      stop: '停止',
      greeting: '您好！请问有什么可以帮您？',
      you: '您',
      error: '出了点问题，请重试。',
      retry: '重试',
      privacy: '仅限一般咨询，请勿分享敏感信息。'
    }
  };
})();
