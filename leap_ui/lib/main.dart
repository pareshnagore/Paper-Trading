import 'package:flutter/material.dart';

import 'api.dart';
import 'app_shell.dart';
import 'push.dart';

const String kBackendUrl = String.fromEnvironment('LEAP_API', defaultValue: 'http://127.0.0.1:8000');

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const LeapApp());
}

class LeapApp extends StatefulWidget {
  const LeapApp({super.key, this.api});

  /// Injectable for tests; the app builds its own client when this is null. Push registration runs
  /// only when the app owns the client, so widget tests never touch Firebase.
  final Api? api;

  @override
  State<LeapApp> createState() => _LeapAppState();
}

class _LeapAppState extends State<LeapApp> {
  late final Api _api = widget.api ?? Api(baseUrl: kBackendUrl);

  @override
  void initState() {
    super.initState();
    if (widget.api == null) PushService(_api).start();
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Sulfur',
      debugShowCheckedModeBanner: false,
      navigatorKey: PushService.navigatorKey,
      theme: ThemeData(colorSchemeSeed: Colors.teal, useMaterial3: true),
      home: TokenGate(api: _api),
    );
  }
}

/// Requires today's Upstox token before anything else. The token lives in backend memory
/// only; this widget keeps it just long enough to send it and then clears the field.
class TokenGate extends StatefulWidget {
  const TokenGate({super.key, required this.api});
  final Api api;

  @override
  State<TokenGate> createState() => _TokenGateState();
}

class _TokenGateState extends State<TokenGate> {
  final _ctrl = TextEditingController();
  bool _busy = false;
  String? _error;
  bool _ready = false;

  @override
  void initState() {
    super.initState();
    _checkExisting();
  }

  Future<void> _checkExisting() async {
    try {
      final set = await widget.api.tokenSet();
      if (mounted && set) setState(() => _ready = true);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  Future<void> _submit() async {
    final token = _ctrl.text.trim();
    if (token.length < 20) {
      setState(() => _error = 'Token looks too short.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.api.setToken(token);
      _ctrl.clear();
      if (mounted) setState(() => _ready = true);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_ready) return AppShell(api: widget.api);
    return Scaffold(
      appBar: AppBar(title: const Text("Today's session")),
      body: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text("Paste today's Upstox access token to start the feed."),
            const SizedBox(height: 12),
            TextField(
              controller: _ctrl,
              obscureText: true,
              enabled: !_busy,
              decoration: const InputDecoration(
                  labelText: 'Access token', border: OutlineInputBorder()),
            ),
            const SizedBox(height: 12),
            if (_error != null)
              Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
            const SizedBox(height: 12),
            FilledButton(
              onPressed: _busy ? null : _submit,
              child: Text(_busy ? 'Starting feed...' : 'Start feed'),
            ),
          ],
        ),
      ),
    );
  }
}
