/// 빌드할 때 정하는 값. `flutter run --dart-define=WEB_URL=https://…`
///
/// 기본값은 Android 에뮬레이터에서 PC의 로컬 Compose(웹 8080)를 가리킨다.
/// 실기기·시연 빌드는 AWS 주소를 꼭 넣는다.
class AppConfig {
  static const webUrl = String.fromEnvironment('WEB_URL', defaultValue: 'http://10.0.2.2:8080/');

  /// 웹 화면이 앱 안에서 열렸는지 알 수 있게 User-Agent 끝에 붙인다
  static const userAgentSuffix = 'LetsLatsApp/1.0';

  static Uri get home => Uri.parse(webUrl);
}
