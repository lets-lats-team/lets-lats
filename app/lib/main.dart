import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'web_shell.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  // 웹 화면이 흰 바탕이라 상태 표시줄도 흰 바탕 · 어두운 아이콘으로 맞춘다
  SystemChrome.setSystemUIOverlayStyle(const SystemUiOverlayStyle(
    statusBarColor: Colors.white,
    statusBarIconBrightness: Brightness.dark,
    systemNavigationBarColor: Colors.white,
    systemNavigationBarIconBrightness: Brightness.dark,
  ));
  runApp(const LetsLatsApp());
}

class LetsLatsApp extends StatelessWidget {
  const LetsLatsApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: "LET'S LATS",
      debugShowCheckedModeBanner: false,
      theme: ThemeData(colorSchemeSeed: const Color(0xFFA50034), useMaterial3: true),
      home: const WebShell(),
    );
  }
}
