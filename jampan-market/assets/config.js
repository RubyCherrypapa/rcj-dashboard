/* 좌판장터 프론트엔드 설정
   ──────────────────────────────────────────────
   API_BASE : 백엔드 주소. 오라클 서버에 jampan-api 를 설치하면
              Caddy 가 https://<서버도메인>/market-api/* 를 127.0.0.1:8001 로 넘깁니다.

   · 다른 서버로 옮겼다면 이 값만 바꾸면 됩니다.
   · 주소 뒤에 ?api=https://... 를 붙이면 그 주소로 임시 연결됩니다.
*/
window.JAMPAN_CONFIG = {
  API_BASE: 'https://129-203-181-176.sslip.io/market-api',
};
