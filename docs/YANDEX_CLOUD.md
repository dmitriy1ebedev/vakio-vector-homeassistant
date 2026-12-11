# Облачный режим Vector через API Яндекса / Vector via Yandex Smart Home

Этот режим использует **официальный API Яндекса**, а не API производителя VAKIO и не локальный MQTT. Он не использует учётные данные Yandex.Station. Существующий локальный MQTT-режим не меняется. В текущей версии выбирается один транспорт для одной установки интеграции.

1. В [Яндекс OAuth](https://oauth.yandex.ru/) зарегистрируйте собственное веб-приложение. В качестве Redirect URI укажите `https://my.home-assistant.io/redirect/oauth` (либо точный callback вашего HA, если My Home Assistant отключён). Разрешите `iot:view`; добавьте `iot:control` только если планируете управление.
2. В Home Assistant добавьте **учётные данные приложения** для VAKIO Vector, используя ID и секрет созданного приложения. Не посылайте секрет, токен или callback в чат, issue или Git.
3. При настройке VAKIO Vector выберите **Use official Yandex Smart Home cloud**, пройдите обычный экран согласия Яндекса и выберите ровно один Вектор из полученного списка. По умолчанию режим только читает; переключатель **Allow control** явно запрашивает дополнительный доступ.
4. После подключения проверьте состояние вентилятора, скорость и температуру; при разрешённых командах сначала проверьте одну обратимую настройку и верните исходное состояние. Подтверждение API само по себе не считается изменением, используется обратное чтение. Не экспортируйте эту же облачную сущность обратно в Яндекс.

Набор команд зависит от фактически объявленных возможностей. У исследованного Vector облако объявляет восемь скоростей, Auto/приток, нагрев и работу без нагрева, уставку 5–30 °C, подсветку и показание температуры. Это не добавляет восьмую скорость в локальный MQTT. Основная единая сущность — fan; дополнительные органы управления остаются в HA. При отключении облака состояние недоступно, скрытого переключения на другой транспорт нет.

## English

This is an opt-in transport for the public Yandex Smart Home API, not direct VAKIO cloud or local MQTT. Register your own Web OAuth application; add the exact Home Assistant redirect URI and allow `iot:view`. Add `iot:control` only if you explicitly wish to send commands. Enter the application credentials in Home Assistant, then choose the Yandex cloud path and explicitly select your device. Never copy credentials from another integration or put credentials in logs or source control. The cloud transport uses only advertised capabilities and confirms writes by reading state back. Do not export the same device back to Yandex.

- [Yandex Smart Home API](https://yandex.ru/dev/dialogs/smart-home/doc/ru/concepts/platform-protocol)
- [Home Assistant OAuth application credentials](https://contributors.home-assistant.io/core/integrations/oauth2/)
