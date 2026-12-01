/// 웹뷰 안에서 열 주소와 기기 앱(브라우저 등)으로 넘길 주소를 가른다.
///
/// - 웹 화면과 같은 출처(scheme + host + port)는 웹뷰에서 연다.
/// - 그 밖의 http(s)는 기기 브라우저로 넘긴다. S3 서명 주소(SHD 내려받기)가 여기에 해당한다.
///   웹은 내려받기를 `<a href>`로 하므로 웹뷰가 그 주소로 이동하려 할 때 가로챈다.
/// - tel:, mailto: 같은 다른 scheme도 기기 앱으로 넘긴다.
/// - about:blank, data:, blob:은 웹뷰 내부 동작이라 그대로 둔다.
enum UrlAction { stayInWebView, openExternally }

UrlAction decide(Uri target, Uri home) {
  const internalSchemes = {'about', 'data', 'blob', 'javascript'};
  if (internalSchemes.contains(target.scheme)) return UrlAction.stayInWebView;
  if (target.scheme != 'http' && target.scheme != 'https') return UrlAction.openExternally;
  return sameOrigin(target, home) ? UrlAction.stayInWebView : UrlAction.openExternally;
}

bool sameOrigin(Uri a, Uri b) =>
    a.scheme == b.scheme && a.host.toLowerCase() == b.host.toLowerCase() && _port(a) == _port(b);

int _port(Uri u) => u.hasPort ? u.port : (u.scheme == 'https' ? 443 : 80);
