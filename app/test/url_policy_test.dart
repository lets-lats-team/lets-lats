import 'package:flutter_test/flutter_test.dart';
import 'package:lets_lats_app/url_policy.dart';

void main() {
  final home = Uri.parse('http://10.0.2.2:8080/');

  test('같은 출처의 웹 화면은 웹뷰에서 연다', () {
    expect(decide(Uri.parse('http://10.0.2.2:8080/#projects'), home), UrlAction.stayInWebView);
    expect(decide(Uri.parse('http://10.0.2.2:8080/api/auth/me'), home), UrlAction.stayInWebView);
  });

  test('S3 서명 주소(SHD 내려받기)는 기기 브라우저로 넘긴다', () {
    final s3 = Uri.parse('http://localhost:9000/latser/exports/a.shd?X-Amz-Signature=abc');
    expect(decide(s3, home), UrlAction.openExternally);
    expect(decide(Uri.parse('https://bucket.s3.ap-northeast-2.amazonaws.com/a.shd'), Uri.parse('https://lats.example.com/')),
        UrlAction.openExternally);
  });

  test('포트나 scheme이 다르면 다른 출처다', () {
    expect(decide(Uri.parse('http://10.0.2.2:9000/'), home), UrlAction.openExternally);
    expect(decide(Uri.parse('https://10.0.2.2:8080/'), home), UrlAction.openExternally);
    expect(sameOrigin(Uri.parse('https://a.com/x'), Uri.parse('https://A.com:443/')), isTrue);
  });

  test('전화 · 메일은 기기 앱, 웹뷰 내부 scheme은 그대로', () {
    expect(decide(Uri.parse('tel:01012345678'), home), UrlAction.openExternally);
    expect(decide(Uri.parse('mailto:a@b.c'), home), UrlAction.openExternally);
    expect(decide(Uri.parse('about:blank'), home), UrlAction.stayInWebView);
  });
}
