import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:leap_ui/api.dart';

Api _api(http.Response Function(http.Request) handler, List<http.Request> log) {
  final client = MockClient((req) async {
    log.add(req);
    return handler(req);
  });
  return Api(baseUrl: 'http://test', client: client);
}

void main() {
  orderDetailTests();
  test('bracket buy sends the stop inside the order body', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(
        jsonEncode({'order_id': 'or_1', 'status': 'PENDING', 'stop_rule_id': 'sr_1'}), 200), log);
    final r = await api.placeOrder(
      tradeId: 'tr_1', side: 'BUY', orderType: 'LIMIT', qty: 10,
      limitPrice: '1400', stopPrice: '1380',
    );
    expect(r['stop_rule_id'], 'sr_1');
    final body = jsonDecode(log.single.body) as Map<String, dynamic>;
    expect(body['stop'], {'kind': 'INTRADAY_HARD', 'stop_price': '1380'});
    expect(body['limit_price'], '1400');
    expect(body.containsKey('thesis'), isFalse);
  });

  test('market buy omits limit_price and stop when not given', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'order_id': 'or_2', 'status': 'PENDING'}), 200), log);
    await api.placeOrder(tradeId: 'tr_1', side: 'BUY', orderType: 'MARKET', qty: 5);
    final body = jsonDecode(log.single.body) as Map<String, dynamic>;
    expect(body.containsKey('limit_price'), isFalse);
    expect(body.containsKey('stop'), isFalse);
  });

  test('backend detail is passed through on 422', () async {
    final api = _api((_) => http.Response(
        jsonEncode({'detail': 'initial long stop 1420 must be below average cost 1400'}), 422), []);
    expect(
      () => api.setStop(tradeId: 'tr_1', kind: 'INTRADAY_HARD', stopPrice: '1420'),
      throwsA(isA<ApiException>().having((e) => e.message, 'message',
          contains('must be below average cost'))),
    );
  });

  test('unreachable backend gives a clear message, not a crash', () async {
    final client = MockClient((_) async => throw http.ClientException('connection refused'));
    final api = Api(baseUrl: 'http://test', client: client);
    expect(
      () => api.portfolios(),
      throwsA(isA<ApiException>().having((e) => e.status, 'status', 0)),
    );
  });

  test('cancel posts to the order cancel route', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(
        jsonEncode({'order_id': 'or_9', 'status': 'CANCELLED', 'filled_qty': 0}), 200), log);
    final r = await api.cancelOrder('or_9');
    expect(r['status'], 'CANCELLED');
    expect(log.single.url.path, '/orders/or_9/cancel');
    expect(log.single.method, 'POST');
  });

  test('orders query passes the portfolio filter', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode([]), 200), log);
    await api.orders(portfolioId: 'pf_1');
    expect(log.single.url.queryParameters, {'portfolio_id': 'pf_1'});
  });
  test('edit sends a PATCH with qty, limit and validity', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'order_id': 'or_3', 'qty': 20}), 200), log);
    await api.editOrder(orderId: 'or_3', qty: 20, limitPrice: '990', validity: 'DAY');
    expect(log.single.method, 'PATCH');
    expect(log.single.url.path, '/orders/or_3');
    final body = jsonDecode(log.single.body) as Map<String, dynamic>;
    expect(body, {'qty': 20, 'limit_price': '990', 'validity': 'DAY'});
  });
  test('edit a buy to trigger sends kind TRIGGER with the trigger price', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'order_id': 'or_3'}), 200), log);
    await api.editOrder(
        orderId: 'or_3', qty: 10, limitPrice: '1000', validity: 'GTC', kind: 'TRIGGER', triggerPrice: '990');
    final body = jsonDecode(log.single.body) as Map<String, dynamic>;
    expect(body, {'qty': 10, 'limit_price': '1000', 'validity': 'GTC', 'kind': 'TRIGGER', 'trigger_price': '990'});
  });
  test('a trailing stop is sent as a gap, never as a stop price', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(
        jsonEncode({'order_id': 'or_5', 'sl_kind': 'TRAILING_GAP', 'trigger_price': '1440'}), 200), log);
    final r = await api.setStop(tradeId: 'tr_1', kind: 'TRAILING_GAP', trailGap: '10', qty: 5);
    expect(r['trigger_price'], '1440');
    expect(log.single.url.path, '/trades/tr_1/stops');
    final body = jsonDecode(log.single.body) as Map<String, dynamic>;
    expect(body, {'kind': 'TRAILING_GAP', 'trail_gap': '10', 'qty': 5});
    expect(body.containsKey('stop_price'), isFalse);
  });
  test('editing a trailing stop sends trail_gap and no trigger price', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'order_id': 'or_5'}), 200), log);
    await api.editSell(orderId: 'or_5', qty: 5, kind: 'SL', slKind: 'TRAILING_GAP', trailGap: '12');
    final body = jsonDecode(log.single.body) as Map<String, dynamic>;
    expect(body, {'qty': 5, 'kind': 'SL', 'validity': 'GTC', 'sl_kind': 'TRAILING_GAP', 'trail_gap': '12'});
    expect(body.containsKey('trigger_price'), isFalse);
  });
  test('a buy with a trailing bracket carries the gap inside the stop object', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'order_id': 'or_6', 'status': 'PENDING'}), 200), log);
    await api.placeOrder(tradeId: 'tr_1', side: 'BUY', orderType: 'LIMIT', qty: 5,
        limitPrice: '1400', stopKind: 'TRAILING_GAP', trailGap: '8');
    final body = jsonDecode(log.single.body) as Map<String, dynamic>;
    expect(body['stop'], {'kind': 'TRAILING_GAP', 'trail_gap': '8'});
  });
  test('exit all posts to the exit-all route and passes the 409 reason through', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'detail': 'no usable order book for this instrument; nothing cancelled'}), 409), log);
    await expectLater(
      api.exitAll('tr_7'),
      throwsA(isA<ApiException>().having((e) => e.message, 'message', contains('nothing cancelled'))),
    );
    expect(log.single.url.path, '/trades/tr_7/exit-all');
    expect(log.single.method, 'POST');
  });

  test('exit all success returns the market sell and fill counts', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'trade_id': 'tr_7', 'requested_qty': 10,
        'order_id': 'or_x', 'status': 'FILLED', 'filled_qty': 10, 'cancelled': ['or_s']}), 200), log);
    final r = await api.exitAll('tr_7');
    expect(r['status'], 'FILLED');
    expect(r['cancelled'], ['or_s']);
  });

  test('edit sell sends kind and stop fields, and omits null ones', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'order_id': 'or_s', 'status': 'WAITING_TRIGGER'}), 200), log);
    await api.editSell(orderId: 'or_s', qty: 60, kind: 'SL', slKind: 'INTRADAY_HARD', triggerPrice: '1300');
    expect(log.single.method, 'PATCH');
    expect(log.single.url.path, '/orders/or_s');
    expect(jsonDecode(log.single.body), {'qty': 60, 'kind': 'SL', 'validity': 'GTC',
        'sl_kind': 'INTRADAY_HARD', 'trigger_price': '1300'});
  });

  test('switch stop to limit sends kind LIMIT with a limit price and no trigger', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'order_id': 'or_s', 'status': 'PENDING'}), 200), log);
    await api.editSell(orderId: 'or_s', qty: 100, kind: 'LIMIT', limitPrice: '1500', validity: 'DAY');
    expect(jsonDecode(log.single.body), {'qty': 100, 'kind': 'LIMIT', 'validity': 'DAY', 'limit_price': '1500'});
  });

  test('set stop sends an optional quantity only when given', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'state': 'ORDER'}), 200), log);
    await api.setStop(tradeId: 'tr_1', kind: 'DAILY_CLOSE', stopPrice: '1380', qty: 60);
    expect(jsonDecode(log.single.body), {'kind': 'DAILY_CLOSE', 'stop_price': '1380', 'qty': 60});
  });

  test('a stop set before the fill sends the planned entry', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'state': 'PENDING_ENTRY'}), 200), log);
    final r = await api.setStop(tradeId: 'tr_1', kind: 'INTRADAY_HARD', stopPrice: '1300',
        plannedEntry: '1400');
    expect(r['state'], 'PENDING_ENTRY');
    expect(jsonDecode(log.single.body),
        {'kind': 'INTRADAY_HARD', 'stop_price': '1300', 'planned_entry': '1400'});
  });

  test('trigger sends trigger_price and limit to the trigger route', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(jsonEncode({'order_id': 'or_t', 'status': 'WAITING_TRIGGER',
        'trigger_price': '38'}), 200), log);
    final r = await api.placeTrigger(tradeId: 'tr_1', qty: 1, limitPrice: '38.1',
        triggerPrice: '38', validity: 'DAY');
    expect(r['status'], 'WAITING_TRIGGER');
    expect(log.single.url.path, '/orders/trigger');
    expect(jsonDecode(log.single.body), {'trade_id': 'tr_1', 'qty': 1, 'limit_price': '38.1',
        'trigger_price': '38', 'validity': 'DAY'});
  });
}

void orderDetailTests() {
  test('order list and detail carry the backend avg_fill_price as a string', () async {
    final api = _api((req) => http.Response(
        jsonEncode(req.url.path == '/orders'
            ? [{'id': 'or_3', 'status': 'PARTIALLY_FILLED', 'filled_qty': 50, 'qty': 100,
                'avg_fill_price': '1400.80'}]
            : {'order_id': 'or_3', 'avg_fill_price': null, 'fills': []}),
        200), []);
    final rows = await api.orders(portfolioId: 'pf_1');
    expect(rows.single['avg_fill_price'], '1400.80');
    expect(rows.single['filled_qty'], 50);
    final d = await api.orderDetail('or_3');
    expect(d['avg_fill_price'], isNull);
  });

  test('order detail returns executions with their prices', () async {
    final log = <http.Request>[];
    final api = _api((_) => http.Response(
        jsonEncode({'order_id': 'or_2', 'status': 'FILLED', 'fills': [
          {'price': '1400.50', 'qty': 10, 'level': 0, 'snapshot_id': 's1'},
        ]}), 200), log);
    final d = await api.orderDetail('or_2');
    expect(log.single.url.path, '/orders/or_2');
    expect((d['fills'] as List).single['price'], '1400.50');
  });
}
