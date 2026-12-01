import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:url_launcher/url_launcher.dart';
import 'package:webview_flutter/webview_flutter.dart';

import 'config.dart';
import 'url_policy.dart';

const _brand = Color(0xFFA50034);
const _charcoal = Color(0xFF212121);

/// 웹 화면 전체를 띄우는 웹뷰.
/// 앱이 맡는 일은 뒤로 가기, 외부 주소 넘기기, 연결 실패 화면뿐이고 기능은 모두 웹에 있다.
/// (파일 선택과 내려받기 확인은 W6에서 더한다)
class WebShell extends StatefulWidget {
  const WebShell({super.key});

  @override
  State<WebShell> createState() => _WebShellState();
}

class _WebShellState extends State<WebShell> {
  late final WebViewController _controller;
  int _progress = 0;
  String? _error;

  @override
  void initState() {
    super.initState();
    _controller = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..setBackgroundColor(Colors.white)
      ..setNavigationDelegate(NavigationDelegate(
        onNavigationRequest: _onNavigation,
        onProgress: (p) => setState(() => _progress = p),
        onPageStarted: (_) => setState(() => _error = null),
        onWebResourceError: (e) {
          // 이미지 하나가 실패한 것과 화면 자체가 안 열린 것을 구분한다
          if (e.isForMainFrame ?? true) setState(() => _error = e.description);
        },
      ));
    _setUserAgent();
    _controller.loadRequest(AppConfig.home);
  }

  Future<void> _setUserAgent() async {
    final current = await _controller.getUserAgent();
    if (current != null && !current.contains(AppConfig.userAgentSuffix)) {
      await _controller.setUserAgent('$current ${AppConfig.userAgentSuffix}');
    }
  }

  Future<NavigationDecision> _onNavigation(NavigationRequest request) async {
    final target = Uri.tryParse(request.url);
    if (target == null) return NavigationDecision.prevent;
    if (decide(target, AppConfig.home) == UrlAction.stayInWebView) return NavigationDecision.navigate;
    final opened = await launchUrl(target, mode: LaunchMode.externalApplication);
    if (!opened && mounted) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('이 주소를 열 수 있는 앱이 없습니다.')));
    }
    return NavigationDecision.prevent;
  }

  /// 웹뷰 기록이 있으면 웹뷰에서 뒤로, 없으면 앱을 닫는다
  Future<void> _onBack() async {
    if (_error == null && await _controller.canGoBack()) {
      await _controller.goBack();
    } else {
      await SystemNavigator.pop();
    }
  }

  void _retry() {
    setState(() => _error = null);
    _controller.reload();
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _onBack();
      },
      child: Scaffold(
        backgroundColor: Colors.white,
        body: SafeArea(
          child: Stack(children: [
            WebViewWidget(controller: _controller),
            if (_progress < 100 && _error == null)
              LinearProgressIndicator(value: _progress / 100, minHeight: 2, color: _brand, backgroundColor: Colors.transparent),
            if (_error != null) _OfflineView(message: _error!, onRetry: _retry),
          ]),
        ),
      ),
    );
  }
}

class _OfflineView extends StatelessWidget {
  const _OfflineView({required this.message, required this.onRetry});
  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return ColoredBox(
      color: Colors.white,
      child: Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Icon(Icons.wifi_off_rounded, size: 40, color: _charcoal),
            const SizedBox(height: 16),
            const Text('서버에 연결할 수 없습니다', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w800, color: _charcoal)),
            const SizedBox(height: 8),
            Text('네트워크 연결을 확인한 뒤 다시 시도해 주세요.\n주소: ${AppConfig.webUrl}',
                style: const TextStyle(fontSize: 14, height: 1.5, color: Color(0xFF68636A))),
            const SizedBox(height: 4),
            Text(message, style: const TextStyle(fontSize: 12, color: Color(0xFF9A949B))),
            const SizedBox(height: 24),
            SizedBox(
              width: double.infinity,
              height: 50,
              child: FilledButton(
                style: FilledButton.styleFrom(backgroundColor: _brand, shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10))),
                onPressed: onRetry,
                child: const Text('다시 시도', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
              ),
            ),
          ]),
        ),
      ),
    );
  }
}
