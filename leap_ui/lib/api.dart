import 'dart:convert';

import 'package:http/http.dart' as http;

/// Thin client for the paper-trading FastAPI backend.
///
/// Money and prices come back as decimal strings. They are kept as strings here and
/// only shown, never used for arithmetic, so no binary-float rounding enters the UI.
class ApiException implements Exception {
  final int status;
  final String message;
  ApiException(this.status, this.message);

  @override
  String toString() => message;
}

class Api {
  Api({required this.baseUrl, http.Client? client}) : _client = client ?? http.Client();

  final String baseUrl;
  final http.Client _client;

  Uri _u(String path, [Map<String, String>? query]) =>
      Uri.parse('$baseUrl$path').replace(queryParameters: query);

  Future<dynamic> _get(String path, [Map<String, String>? query]) async =>
      _send(() => _client.get(_u(path, query)));

  Future<dynamic> _post(String path, [Map<String, dynamic>? body]) async => _send(() =>
      _client.post(_u(path),
          headers: {'content-type': 'application/json'},
          body: body == null ? null : jsonEncode(body)));

  Future<dynamic> _patch(String path, Map<String, dynamic> body) async => _send(() =>
      _client.patch(_u(path),
          headers: {'content-type': 'application/json'},
          body: jsonEncode(body)));

  Future<dynamic> _send(Future<http.Response> Function() call) async {
    final http.Response r;
    try {
      r = await call();
    } catch (e) {
      throw ApiException(0, 'Backend unreachable. Is it running on $baseUrl?');
    }
    final decoded = r.body.isEmpty ? null : jsonDecode(utf8.decode(r.bodyBytes));
    if (r.statusCode >= 400) {
      // FastAPI puts the reason in `detail`. Pass it through unchanged.
      final detail = decoded is Map && decoded['detail'] != null
          ? decoded['detail'].toString()
          : 'HTTP ${r.statusCode}';
      throw ApiException(r.statusCode, detail);
    }
    return decoded;
  }

  Future<Map<String, dynamic>> setToken(String token) async =>
      Map<String, dynamic>.from(await _post('/session/token', {'token': token}));

  Future<bool> tokenSet() async =>
      (await _get('/session/status'))['token_set'] == true;

  Future<List<Map<String, dynamic>>> portfolios() async =>
      _list(await _get('/portfolios'));

  Future<Map<String, dynamic>> readout(String portfolioId) async =>
      Map<String, dynamic>.from(await _get('/portfolios/$portfolioId/readout'));

  Future<String> createTrade({
    required String portfolio,
    required String instrumentKey,
    required String symbol,
    String? thesis,
  }) async {
    final r = await _post('/trades', {
      'portfolio': portfolio,
      'instrument_key': instrumentKey,
      'symbol': symbol,
      'thesis': ?(thesis == null || thesis.isEmpty ? null : thesis),
    });
    return r['trade_id'] as String;
  }

  /// Place a buy or sell. [stopPrice] attaches a bracket stop (BUY only).
  Future<Map<String, dynamic>> placeOrder({
    required String tradeId,
    required String side,
    required String orderType,
    required int qty,
    String? limitPrice,
    String validity = 'GTC',
    String? stopKind,
    String? stopPrice,
    String? trailGap,
  }) async {
    final body = <String, dynamic>{
      'trade_id': tradeId,
      'side': side,
      'order_type': orderType,
      'qty': qty,
      'validity': validity,
      'limit_price': ?limitPrice,
      if (stopPrice != null || trailGap != null)
        'stop': {
          'kind': stopKind ?? 'INTRADAY_HARD',
          'stop_price': ?stopPrice,
          'trail_gap': ?trailGap,
        },
    };
    return Map<String, dynamic>.from(await _post('/orders', body));
  }

  /// BUY LIMIT trigger: waits until LTP reaches the trigger. Limit must be at or above trigger.
  Future<Map<String, dynamic>> placeTrigger({
    required String tradeId,
    required int qty,
    required String limitPrice,
    required String triggerPrice,
    String validity = 'DAY',
  }) async =>
      Map<String, dynamic>.from(await _post('/orders/trigger', {
        'trade_id': tradeId,
        'qty': qty,
        'limit_price': limitPrice,
        'trigger_price': triggerPrice,
        'validity': validity,
      }));

  /// Edit an unfilled pending LIMIT order. The backend re-checks cash and refuses fills.
  /// Edit an unfilled buy. kind: LIMIT or TRIGGER; a TRIGGER needs triggerPrice (limit >= trigger).
  Future<Map<String, dynamic>> editOrder({
    required String orderId,
    required int qty,
    required String limitPrice,
    required String validity,
    String? kind,
    String? triggerPrice,
  }) async =>
      Map<String, dynamic>.from(await _patch('/orders/$orderId', {
        'qty': qty,
        'limit_price': limitPrice,
        'validity': validity,
        'kind': ?kind,
        'trigger_price': ?triggerPrice,
      }));

  Future<Map<String, dynamic>> cancelOrder(String orderId) async =>
      Map<String, dynamic>.from(await _post('/orders/$orderId/cancel'));

  /// Exit All Now: cancels every active sell on the trade and sells the whole position at market.
  /// The backend refuses (409) when there is no position or no usable book, and cancels nothing then.
  Future<Map<String, dynamic>> exitAll(String tradeId) async =>
      Map<String, dynamic>.from(await _post('/trades/$tradeId/exit-all'));

  /// Edit an unfilled sell. kind: LIMIT, MARKET or SL. For SL, slKind and triggerPrice are needed.
  Future<Map<String, dynamic>> editSell({
    required String orderId,
    required int qty,
    required String kind,
    String validity = 'GTC',
    String? limitPrice,
    String? slKind,
    String? triggerPrice,
    String? trailGap,
  }) async =>
      Map<String, dynamic>.from(await _patch('/orders/$orderId', {
        'qty': qty,
        'kind': kind,
        'validity': validity,
        'limit_price': ?limitPrice,
        'sl_kind': ?slKind,
        'trigger_price': ?triggerPrice,
        'trail_gap': ?trailGap,
      }));


  /// Protect a trade. For TRAILING_GAP send trailGap instead of stopPrice: the trigger is the
  /// live price minus the gap and then follows every new high.
  Future<Map<String, dynamic>> setStop({
    required String tradeId,
    required String kind,
    String? stopPrice,
    String? trailGap,
    int? qty,
    String? plannedEntry,
  }) async =>
      Map<String, dynamic>.from(await _post('/trades/$tradeId/stops', {
        'kind': kind,
        'stop_price': ?stopPrice,
        'trail_gap': ?trailGap,
        'qty': ?qty,
        'planned_entry': ?plannedEntry,
      }));


  Future<List<Map<String, dynamic>>> orders({String? portfolioId, String? tradeId}) async {
    final q = <String, String>{
      'portfolio_id': ?portfolioId,
      'trade_id': ?tradeId,
    };
    return _list(await _get('/orders', q));
  }

  /// Capital used, total capital, return/ROI and position count for one portfolio.
  Future<Map<String, dynamic>> portfolioSummary(String portfolioId) async =>
      Map<String, dynamic>.from(await _get('/portfolios/$portfolioId/summary'));

  /// Save a new display order for a watchlist. Must list exactly the symbols in it.
  Future<void> reorderWatchlist(String list, List<String> symbols) async =>
      _send(() => _client.put(_u('/watchlists/$list/order'),
          headers: {'content-type': 'application/json'}, body: jsonEncode({'symbols': symbols})));

  Future<Map<String, dynamic>> alerts() async =>
      Map<String, dynamic>.from(await _get('/alerts'));

  /// Cash ledger for one portfolio: opening capital, fills and charges, with a running balance.
  Future<Map<String, dynamic>> ledger(String portfolioId, {int limit = 100}) async =>
      Map<String, dynamic>.from(
          await _get('/ledger', {'portfolio_id': portfolioId, 'limit': '$limit'}));

  /// Candles from Upstox REST. [before] pages backwards: the window ends on that date.
  Future<Map<String, dynamic>> candles(String instrumentKey,
          {String interval = 'day', int bars = 60,
          String? before, bool fresh = false}) async =>
      Map<String, dynamic>.from(await _get(
          '/candles/${Uri.encodeComponent(instrumentKey)}', {
        'interval': interval,
        'bars': '$bars',
        'before': ?before,
        if (fresh) 'fresh': 'true',
      }));

  Future<List<Map<String, dynamic>>> trades(String portfolioId) async =>
      _list(await _get('/trades', {'portfolio_id': portfolioId}));

  /// Every fill for one instrument across all portfolios, with each trade's average entry and
  /// exit price. Feeds the chart's fill dots and price lines; read-only.
  Future<Map<String, dynamic>> fills(String instrumentKey) async =>
      Map<String, dynamic>.from(await _get('/fills', {'instrument_key': instrumentKey}));

  /// Register this device's FCM token. Called on launch and on every token refresh.
  Future<void> registerPushToken(String token) async =>
      _post('/push/token', {'token': token, 'platform': 'android'});

  Future<List<Map<String, dynamic>>> watchlist() async => _list(await _get('/watchlist'));

  Future<Map<String, dynamic>> feedStatus() async =>
      Map<String, dynamic>.from(await _get('/feed/status'));

  /// One order with its executions (`fills`: price, qty, level). Read-only.
  Future<Map<String, dynamic>> orderDetail(String orderId) async =>
      Map<String, dynamic>.from(await _get('/orders/$orderId'));

  /// Fills and stop history for one trade, for the journal screen. Read-only.
  Future<Map<String, dynamic>> trade(String tradeId) async =>
      Map<String, dynamic>.from(await _get('/trades/$tradeId'));

  /// Does today's token reach Upstox? Returns {token_set, upstox_ok, reason}. Never the token.
  Future<Map<String, dynamic>> sessionCheck() async =>
      Map<String, dynamic>.from(await _get('/session/check'));

  Future<List<Map<String, dynamic>>> watchlists() async => _list(await _get('/watchlists'));

  /// NSE equity suggestions for the add-symbol box: symbol prefix, then name matches.
  Future<List<Map<String, dynamic>>> searchInstruments(String q, {int limit = 5}) async =>
      _list(await _get('/instruments/search', {'q': q, 'limit': '$limit'}));

  Future<void> addWatchItem(String list, String symbol) async =>
      _post('/watchlists/$list/items', {'symbol': symbol});

  Future<void> removeWatchItem(String list, String symbol) async =>
      _send(() => _client.delete(_u('/watchlists/$list/items/$symbol')));

  /// Latest traded price per symbol in one watchlist. ltp is null when Upstox returned none.
  Future<Map<String, dynamic>> watchlistQuotes(String list) async =>
      Map<String, dynamic>.from(await _get('/watchlists/$list/quotes'));

  static List<Map<String, dynamic>> _list(dynamic raw) =>
      (raw as List).map((e) => Map<String, dynamic>.from(e as Map)).toList();
}
