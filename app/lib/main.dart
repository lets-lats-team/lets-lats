import 'package:flutter/material.dart';

import 'web_shell.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const LetsLatsApp());
}

const _brand = Color(0xFFA50034);

class LetsLatsApp extends StatelessWidget {
  const LetsLatsApp({super.key});

  @override
  Widget build(BuildContext context) {
    // 기기의 라이트 · 다크 설정을 따른다. 웹 화면도 웹뷰의 prefers-color-scheme으로 같은 테마를 고른다
    return MaterialApp(
      title: "LET'S LATS",
      debugShowCheckedModeBanner: false,
      themeMode: ThemeMode.system,
      theme: ThemeData(colorSchemeSeed: _brand, useMaterial3: true, brightness: Brightness.light),
      darkTheme: ThemeData(colorSchemeSeed: _brand, useMaterial3: true, brightness: Brightness.dark),
      home: const WebShell(),
    );
  }
}
