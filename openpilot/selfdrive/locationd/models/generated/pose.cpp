#include "pose.h"

namespace {
#define DIM 18
#define EDIM 18
#define MEDIM 18
typedef void (*Hfun)(double *, double *, double *);
const static double MAHA_THRESH_4 = 7.814727903251177;
const static double MAHA_THRESH_10 = 7.814727903251177;
const static double MAHA_THRESH_13 = 7.814727903251177;
const static double MAHA_THRESH_14 = 7.814727903251177;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_1751778352317135579) {
   out_1751778352317135579[0] = delta_x[0] + nom_x[0];
   out_1751778352317135579[1] = delta_x[1] + nom_x[1];
   out_1751778352317135579[2] = delta_x[2] + nom_x[2];
   out_1751778352317135579[3] = delta_x[3] + nom_x[3];
   out_1751778352317135579[4] = delta_x[4] + nom_x[4];
   out_1751778352317135579[5] = delta_x[5] + nom_x[5];
   out_1751778352317135579[6] = delta_x[6] + nom_x[6];
   out_1751778352317135579[7] = delta_x[7] + nom_x[7];
   out_1751778352317135579[8] = delta_x[8] + nom_x[8];
   out_1751778352317135579[9] = delta_x[9] + nom_x[9];
   out_1751778352317135579[10] = delta_x[10] + nom_x[10];
   out_1751778352317135579[11] = delta_x[11] + nom_x[11];
   out_1751778352317135579[12] = delta_x[12] + nom_x[12];
   out_1751778352317135579[13] = delta_x[13] + nom_x[13];
   out_1751778352317135579[14] = delta_x[14] + nom_x[14];
   out_1751778352317135579[15] = delta_x[15] + nom_x[15];
   out_1751778352317135579[16] = delta_x[16] + nom_x[16];
   out_1751778352317135579[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_529235350201985894) {
   out_529235350201985894[0] = -nom_x[0] + true_x[0];
   out_529235350201985894[1] = -nom_x[1] + true_x[1];
   out_529235350201985894[2] = -nom_x[2] + true_x[2];
   out_529235350201985894[3] = -nom_x[3] + true_x[3];
   out_529235350201985894[4] = -nom_x[4] + true_x[4];
   out_529235350201985894[5] = -nom_x[5] + true_x[5];
   out_529235350201985894[6] = -nom_x[6] + true_x[6];
   out_529235350201985894[7] = -nom_x[7] + true_x[7];
   out_529235350201985894[8] = -nom_x[8] + true_x[8];
   out_529235350201985894[9] = -nom_x[9] + true_x[9];
   out_529235350201985894[10] = -nom_x[10] + true_x[10];
   out_529235350201985894[11] = -nom_x[11] + true_x[11];
   out_529235350201985894[12] = -nom_x[12] + true_x[12];
   out_529235350201985894[13] = -nom_x[13] + true_x[13];
   out_529235350201985894[14] = -nom_x[14] + true_x[14];
   out_529235350201985894[15] = -nom_x[15] + true_x[15];
   out_529235350201985894[16] = -nom_x[16] + true_x[16];
   out_529235350201985894[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_4557385761740263091) {
   out_4557385761740263091[0] = 1.0;
   out_4557385761740263091[1] = 0.0;
   out_4557385761740263091[2] = 0.0;
   out_4557385761740263091[3] = 0.0;
   out_4557385761740263091[4] = 0.0;
   out_4557385761740263091[5] = 0.0;
   out_4557385761740263091[6] = 0.0;
   out_4557385761740263091[7] = 0.0;
   out_4557385761740263091[8] = 0.0;
   out_4557385761740263091[9] = 0.0;
   out_4557385761740263091[10] = 0.0;
   out_4557385761740263091[11] = 0.0;
   out_4557385761740263091[12] = 0.0;
   out_4557385761740263091[13] = 0.0;
   out_4557385761740263091[14] = 0.0;
   out_4557385761740263091[15] = 0.0;
   out_4557385761740263091[16] = 0.0;
   out_4557385761740263091[17] = 0.0;
   out_4557385761740263091[18] = 0.0;
   out_4557385761740263091[19] = 1.0;
   out_4557385761740263091[20] = 0.0;
   out_4557385761740263091[21] = 0.0;
   out_4557385761740263091[22] = 0.0;
   out_4557385761740263091[23] = 0.0;
   out_4557385761740263091[24] = 0.0;
   out_4557385761740263091[25] = 0.0;
   out_4557385761740263091[26] = 0.0;
   out_4557385761740263091[27] = 0.0;
   out_4557385761740263091[28] = 0.0;
   out_4557385761740263091[29] = 0.0;
   out_4557385761740263091[30] = 0.0;
   out_4557385761740263091[31] = 0.0;
   out_4557385761740263091[32] = 0.0;
   out_4557385761740263091[33] = 0.0;
   out_4557385761740263091[34] = 0.0;
   out_4557385761740263091[35] = 0.0;
   out_4557385761740263091[36] = 0.0;
   out_4557385761740263091[37] = 0.0;
   out_4557385761740263091[38] = 1.0;
   out_4557385761740263091[39] = 0.0;
   out_4557385761740263091[40] = 0.0;
   out_4557385761740263091[41] = 0.0;
   out_4557385761740263091[42] = 0.0;
   out_4557385761740263091[43] = 0.0;
   out_4557385761740263091[44] = 0.0;
   out_4557385761740263091[45] = 0.0;
   out_4557385761740263091[46] = 0.0;
   out_4557385761740263091[47] = 0.0;
   out_4557385761740263091[48] = 0.0;
   out_4557385761740263091[49] = 0.0;
   out_4557385761740263091[50] = 0.0;
   out_4557385761740263091[51] = 0.0;
   out_4557385761740263091[52] = 0.0;
   out_4557385761740263091[53] = 0.0;
   out_4557385761740263091[54] = 0.0;
   out_4557385761740263091[55] = 0.0;
   out_4557385761740263091[56] = 0.0;
   out_4557385761740263091[57] = 1.0;
   out_4557385761740263091[58] = 0.0;
   out_4557385761740263091[59] = 0.0;
   out_4557385761740263091[60] = 0.0;
   out_4557385761740263091[61] = 0.0;
   out_4557385761740263091[62] = 0.0;
   out_4557385761740263091[63] = 0.0;
   out_4557385761740263091[64] = 0.0;
   out_4557385761740263091[65] = 0.0;
   out_4557385761740263091[66] = 0.0;
   out_4557385761740263091[67] = 0.0;
   out_4557385761740263091[68] = 0.0;
   out_4557385761740263091[69] = 0.0;
   out_4557385761740263091[70] = 0.0;
   out_4557385761740263091[71] = 0.0;
   out_4557385761740263091[72] = 0.0;
   out_4557385761740263091[73] = 0.0;
   out_4557385761740263091[74] = 0.0;
   out_4557385761740263091[75] = 0.0;
   out_4557385761740263091[76] = 1.0;
   out_4557385761740263091[77] = 0.0;
   out_4557385761740263091[78] = 0.0;
   out_4557385761740263091[79] = 0.0;
   out_4557385761740263091[80] = 0.0;
   out_4557385761740263091[81] = 0.0;
   out_4557385761740263091[82] = 0.0;
   out_4557385761740263091[83] = 0.0;
   out_4557385761740263091[84] = 0.0;
   out_4557385761740263091[85] = 0.0;
   out_4557385761740263091[86] = 0.0;
   out_4557385761740263091[87] = 0.0;
   out_4557385761740263091[88] = 0.0;
   out_4557385761740263091[89] = 0.0;
   out_4557385761740263091[90] = 0.0;
   out_4557385761740263091[91] = 0.0;
   out_4557385761740263091[92] = 0.0;
   out_4557385761740263091[93] = 0.0;
   out_4557385761740263091[94] = 0.0;
   out_4557385761740263091[95] = 1.0;
   out_4557385761740263091[96] = 0.0;
   out_4557385761740263091[97] = 0.0;
   out_4557385761740263091[98] = 0.0;
   out_4557385761740263091[99] = 0.0;
   out_4557385761740263091[100] = 0.0;
   out_4557385761740263091[101] = 0.0;
   out_4557385761740263091[102] = 0.0;
   out_4557385761740263091[103] = 0.0;
   out_4557385761740263091[104] = 0.0;
   out_4557385761740263091[105] = 0.0;
   out_4557385761740263091[106] = 0.0;
   out_4557385761740263091[107] = 0.0;
   out_4557385761740263091[108] = 0.0;
   out_4557385761740263091[109] = 0.0;
   out_4557385761740263091[110] = 0.0;
   out_4557385761740263091[111] = 0.0;
   out_4557385761740263091[112] = 0.0;
   out_4557385761740263091[113] = 0.0;
   out_4557385761740263091[114] = 1.0;
   out_4557385761740263091[115] = 0.0;
   out_4557385761740263091[116] = 0.0;
   out_4557385761740263091[117] = 0.0;
   out_4557385761740263091[118] = 0.0;
   out_4557385761740263091[119] = 0.0;
   out_4557385761740263091[120] = 0.0;
   out_4557385761740263091[121] = 0.0;
   out_4557385761740263091[122] = 0.0;
   out_4557385761740263091[123] = 0.0;
   out_4557385761740263091[124] = 0.0;
   out_4557385761740263091[125] = 0.0;
   out_4557385761740263091[126] = 0.0;
   out_4557385761740263091[127] = 0.0;
   out_4557385761740263091[128] = 0.0;
   out_4557385761740263091[129] = 0.0;
   out_4557385761740263091[130] = 0.0;
   out_4557385761740263091[131] = 0.0;
   out_4557385761740263091[132] = 0.0;
   out_4557385761740263091[133] = 1.0;
   out_4557385761740263091[134] = 0.0;
   out_4557385761740263091[135] = 0.0;
   out_4557385761740263091[136] = 0.0;
   out_4557385761740263091[137] = 0.0;
   out_4557385761740263091[138] = 0.0;
   out_4557385761740263091[139] = 0.0;
   out_4557385761740263091[140] = 0.0;
   out_4557385761740263091[141] = 0.0;
   out_4557385761740263091[142] = 0.0;
   out_4557385761740263091[143] = 0.0;
   out_4557385761740263091[144] = 0.0;
   out_4557385761740263091[145] = 0.0;
   out_4557385761740263091[146] = 0.0;
   out_4557385761740263091[147] = 0.0;
   out_4557385761740263091[148] = 0.0;
   out_4557385761740263091[149] = 0.0;
   out_4557385761740263091[150] = 0.0;
   out_4557385761740263091[151] = 0.0;
   out_4557385761740263091[152] = 1.0;
   out_4557385761740263091[153] = 0.0;
   out_4557385761740263091[154] = 0.0;
   out_4557385761740263091[155] = 0.0;
   out_4557385761740263091[156] = 0.0;
   out_4557385761740263091[157] = 0.0;
   out_4557385761740263091[158] = 0.0;
   out_4557385761740263091[159] = 0.0;
   out_4557385761740263091[160] = 0.0;
   out_4557385761740263091[161] = 0.0;
   out_4557385761740263091[162] = 0.0;
   out_4557385761740263091[163] = 0.0;
   out_4557385761740263091[164] = 0.0;
   out_4557385761740263091[165] = 0.0;
   out_4557385761740263091[166] = 0.0;
   out_4557385761740263091[167] = 0.0;
   out_4557385761740263091[168] = 0.0;
   out_4557385761740263091[169] = 0.0;
   out_4557385761740263091[170] = 0.0;
   out_4557385761740263091[171] = 1.0;
   out_4557385761740263091[172] = 0.0;
   out_4557385761740263091[173] = 0.0;
   out_4557385761740263091[174] = 0.0;
   out_4557385761740263091[175] = 0.0;
   out_4557385761740263091[176] = 0.0;
   out_4557385761740263091[177] = 0.0;
   out_4557385761740263091[178] = 0.0;
   out_4557385761740263091[179] = 0.0;
   out_4557385761740263091[180] = 0.0;
   out_4557385761740263091[181] = 0.0;
   out_4557385761740263091[182] = 0.0;
   out_4557385761740263091[183] = 0.0;
   out_4557385761740263091[184] = 0.0;
   out_4557385761740263091[185] = 0.0;
   out_4557385761740263091[186] = 0.0;
   out_4557385761740263091[187] = 0.0;
   out_4557385761740263091[188] = 0.0;
   out_4557385761740263091[189] = 0.0;
   out_4557385761740263091[190] = 1.0;
   out_4557385761740263091[191] = 0.0;
   out_4557385761740263091[192] = 0.0;
   out_4557385761740263091[193] = 0.0;
   out_4557385761740263091[194] = 0.0;
   out_4557385761740263091[195] = 0.0;
   out_4557385761740263091[196] = 0.0;
   out_4557385761740263091[197] = 0.0;
   out_4557385761740263091[198] = 0.0;
   out_4557385761740263091[199] = 0.0;
   out_4557385761740263091[200] = 0.0;
   out_4557385761740263091[201] = 0.0;
   out_4557385761740263091[202] = 0.0;
   out_4557385761740263091[203] = 0.0;
   out_4557385761740263091[204] = 0.0;
   out_4557385761740263091[205] = 0.0;
   out_4557385761740263091[206] = 0.0;
   out_4557385761740263091[207] = 0.0;
   out_4557385761740263091[208] = 0.0;
   out_4557385761740263091[209] = 1.0;
   out_4557385761740263091[210] = 0.0;
   out_4557385761740263091[211] = 0.0;
   out_4557385761740263091[212] = 0.0;
   out_4557385761740263091[213] = 0.0;
   out_4557385761740263091[214] = 0.0;
   out_4557385761740263091[215] = 0.0;
   out_4557385761740263091[216] = 0.0;
   out_4557385761740263091[217] = 0.0;
   out_4557385761740263091[218] = 0.0;
   out_4557385761740263091[219] = 0.0;
   out_4557385761740263091[220] = 0.0;
   out_4557385761740263091[221] = 0.0;
   out_4557385761740263091[222] = 0.0;
   out_4557385761740263091[223] = 0.0;
   out_4557385761740263091[224] = 0.0;
   out_4557385761740263091[225] = 0.0;
   out_4557385761740263091[226] = 0.0;
   out_4557385761740263091[227] = 0.0;
   out_4557385761740263091[228] = 1.0;
   out_4557385761740263091[229] = 0.0;
   out_4557385761740263091[230] = 0.0;
   out_4557385761740263091[231] = 0.0;
   out_4557385761740263091[232] = 0.0;
   out_4557385761740263091[233] = 0.0;
   out_4557385761740263091[234] = 0.0;
   out_4557385761740263091[235] = 0.0;
   out_4557385761740263091[236] = 0.0;
   out_4557385761740263091[237] = 0.0;
   out_4557385761740263091[238] = 0.0;
   out_4557385761740263091[239] = 0.0;
   out_4557385761740263091[240] = 0.0;
   out_4557385761740263091[241] = 0.0;
   out_4557385761740263091[242] = 0.0;
   out_4557385761740263091[243] = 0.0;
   out_4557385761740263091[244] = 0.0;
   out_4557385761740263091[245] = 0.0;
   out_4557385761740263091[246] = 0.0;
   out_4557385761740263091[247] = 1.0;
   out_4557385761740263091[248] = 0.0;
   out_4557385761740263091[249] = 0.0;
   out_4557385761740263091[250] = 0.0;
   out_4557385761740263091[251] = 0.0;
   out_4557385761740263091[252] = 0.0;
   out_4557385761740263091[253] = 0.0;
   out_4557385761740263091[254] = 0.0;
   out_4557385761740263091[255] = 0.0;
   out_4557385761740263091[256] = 0.0;
   out_4557385761740263091[257] = 0.0;
   out_4557385761740263091[258] = 0.0;
   out_4557385761740263091[259] = 0.0;
   out_4557385761740263091[260] = 0.0;
   out_4557385761740263091[261] = 0.0;
   out_4557385761740263091[262] = 0.0;
   out_4557385761740263091[263] = 0.0;
   out_4557385761740263091[264] = 0.0;
   out_4557385761740263091[265] = 0.0;
   out_4557385761740263091[266] = 1.0;
   out_4557385761740263091[267] = 0.0;
   out_4557385761740263091[268] = 0.0;
   out_4557385761740263091[269] = 0.0;
   out_4557385761740263091[270] = 0.0;
   out_4557385761740263091[271] = 0.0;
   out_4557385761740263091[272] = 0.0;
   out_4557385761740263091[273] = 0.0;
   out_4557385761740263091[274] = 0.0;
   out_4557385761740263091[275] = 0.0;
   out_4557385761740263091[276] = 0.0;
   out_4557385761740263091[277] = 0.0;
   out_4557385761740263091[278] = 0.0;
   out_4557385761740263091[279] = 0.0;
   out_4557385761740263091[280] = 0.0;
   out_4557385761740263091[281] = 0.0;
   out_4557385761740263091[282] = 0.0;
   out_4557385761740263091[283] = 0.0;
   out_4557385761740263091[284] = 0.0;
   out_4557385761740263091[285] = 1.0;
   out_4557385761740263091[286] = 0.0;
   out_4557385761740263091[287] = 0.0;
   out_4557385761740263091[288] = 0.0;
   out_4557385761740263091[289] = 0.0;
   out_4557385761740263091[290] = 0.0;
   out_4557385761740263091[291] = 0.0;
   out_4557385761740263091[292] = 0.0;
   out_4557385761740263091[293] = 0.0;
   out_4557385761740263091[294] = 0.0;
   out_4557385761740263091[295] = 0.0;
   out_4557385761740263091[296] = 0.0;
   out_4557385761740263091[297] = 0.0;
   out_4557385761740263091[298] = 0.0;
   out_4557385761740263091[299] = 0.0;
   out_4557385761740263091[300] = 0.0;
   out_4557385761740263091[301] = 0.0;
   out_4557385761740263091[302] = 0.0;
   out_4557385761740263091[303] = 0.0;
   out_4557385761740263091[304] = 1.0;
   out_4557385761740263091[305] = 0.0;
   out_4557385761740263091[306] = 0.0;
   out_4557385761740263091[307] = 0.0;
   out_4557385761740263091[308] = 0.0;
   out_4557385761740263091[309] = 0.0;
   out_4557385761740263091[310] = 0.0;
   out_4557385761740263091[311] = 0.0;
   out_4557385761740263091[312] = 0.0;
   out_4557385761740263091[313] = 0.0;
   out_4557385761740263091[314] = 0.0;
   out_4557385761740263091[315] = 0.0;
   out_4557385761740263091[316] = 0.0;
   out_4557385761740263091[317] = 0.0;
   out_4557385761740263091[318] = 0.0;
   out_4557385761740263091[319] = 0.0;
   out_4557385761740263091[320] = 0.0;
   out_4557385761740263091[321] = 0.0;
   out_4557385761740263091[322] = 0.0;
   out_4557385761740263091[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_5260140527280811985) {
   out_5260140527280811985[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_5260140527280811985[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_5260140527280811985[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_5260140527280811985[3] = dt*state[12] + state[3];
   out_5260140527280811985[4] = dt*state[13] + state[4];
   out_5260140527280811985[5] = dt*state[14] + state[5];
   out_5260140527280811985[6] = state[6];
   out_5260140527280811985[7] = state[7];
   out_5260140527280811985[8] = state[8];
   out_5260140527280811985[9] = state[9];
   out_5260140527280811985[10] = state[10];
   out_5260140527280811985[11] = state[11];
   out_5260140527280811985[12] = state[12];
   out_5260140527280811985[13] = state[13];
   out_5260140527280811985[14] = state[14];
   out_5260140527280811985[15] = state[15];
   out_5260140527280811985[16] = state[16];
   out_5260140527280811985[17] = state[17];
}
void F_fun(double *state, double dt, double *out_3012278253601338580) {
   out_3012278253601338580[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3012278253601338580[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3012278253601338580[2] = 0;
   out_3012278253601338580[3] = 0;
   out_3012278253601338580[4] = 0;
   out_3012278253601338580[5] = 0;
   out_3012278253601338580[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3012278253601338580[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3012278253601338580[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3012278253601338580[9] = 0;
   out_3012278253601338580[10] = 0;
   out_3012278253601338580[11] = 0;
   out_3012278253601338580[12] = 0;
   out_3012278253601338580[13] = 0;
   out_3012278253601338580[14] = 0;
   out_3012278253601338580[15] = 0;
   out_3012278253601338580[16] = 0;
   out_3012278253601338580[17] = 0;
   out_3012278253601338580[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3012278253601338580[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3012278253601338580[20] = 0;
   out_3012278253601338580[21] = 0;
   out_3012278253601338580[22] = 0;
   out_3012278253601338580[23] = 0;
   out_3012278253601338580[24] = 0;
   out_3012278253601338580[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3012278253601338580[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3012278253601338580[27] = 0;
   out_3012278253601338580[28] = 0;
   out_3012278253601338580[29] = 0;
   out_3012278253601338580[30] = 0;
   out_3012278253601338580[31] = 0;
   out_3012278253601338580[32] = 0;
   out_3012278253601338580[33] = 0;
   out_3012278253601338580[34] = 0;
   out_3012278253601338580[35] = 0;
   out_3012278253601338580[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3012278253601338580[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3012278253601338580[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3012278253601338580[39] = 0;
   out_3012278253601338580[40] = 0;
   out_3012278253601338580[41] = 0;
   out_3012278253601338580[42] = 0;
   out_3012278253601338580[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3012278253601338580[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3012278253601338580[45] = 0;
   out_3012278253601338580[46] = 0;
   out_3012278253601338580[47] = 0;
   out_3012278253601338580[48] = 0;
   out_3012278253601338580[49] = 0;
   out_3012278253601338580[50] = 0;
   out_3012278253601338580[51] = 0;
   out_3012278253601338580[52] = 0;
   out_3012278253601338580[53] = 0;
   out_3012278253601338580[54] = 0;
   out_3012278253601338580[55] = 0;
   out_3012278253601338580[56] = 0;
   out_3012278253601338580[57] = 1;
   out_3012278253601338580[58] = 0;
   out_3012278253601338580[59] = 0;
   out_3012278253601338580[60] = 0;
   out_3012278253601338580[61] = 0;
   out_3012278253601338580[62] = 0;
   out_3012278253601338580[63] = 0;
   out_3012278253601338580[64] = 0;
   out_3012278253601338580[65] = 0;
   out_3012278253601338580[66] = dt;
   out_3012278253601338580[67] = 0;
   out_3012278253601338580[68] = 0;
   out_3012278253601338580[69] = 0;
   out_3012278253601338580[70] = 0;
   out_3012278253601338580[71] = 0;
   out_3012278253601338580[72] = 0;
   out_3012278253601338580[73] = 0;
   out_3012278253601338580[74] = 0;
   out_3012278253601338580[75] = 0;
   out_3012278253601338580[76] = 1;
   out_3012278253601338580[77] = 0;
   out_3012278253601338580[78] = 0;
   out_3012278253601338580[79] = 0;
   out_3012278253601338580[80] = 0;
   out_3012278253601338580[81] = 0;
   out_3012278253601338580[82] = 0;
   out_3012278253601338580[83] = 0;
   out_3012278253601338580[84] = 0;
   out_3012278253601338580[85] = dt;
   out_3012278253601338580[86] = 0;
   out_3012278253601338580[87] = 0;
   out_3012278253601338580[88] = 0;
   out_3012278253601338580[89] = 0;
   out_3012278253601338580[90] = 0;
   out_3012278253601338580[91] = 0;
   out_3012278253601338580[92] = 0;
   out_3012278253601338580[93] = 0;
   out_3012278253601338580[94] = 0;
   out_3012278253601338580[95] = 1;
   out_3012278253601338580[96] = 0;
   out_3012278253601338580[97] = 0;
   out_3012278253601338580[98] = 0;
   out_3012278253601338580[99] = 0;
   out_3012278253601338580[100] = 0;
   out_3012278253601338580[101] = 0;
   out_3012278253601338580[102] = 0;
   out_3012278253601338580[103] = 0;
   out_3012278253601338580[104] = dt;
   out_3012278253601338580[105] = 0;
   out_3012278253601338580[106] = 0;
   out_3012278253601338580[107] = 0;
   out_3012278253601338580[108] = 0;
   out_3012278253601338580[109] = 0;
   out_3012278253601338580[110] = 0;
   out_3012278253601338580[111] = 0;
   out_3012278253601338580[112] = 0;
   out_3012278253601338580[113] = 0;
   out_3012278253601338580[114] = 1;
   out_3012278253601338580[115] = 0;
   out_3012278253601338580[116] = 0;
   out_3012278253601338580[117] = 0;
   out_3012278253601338580[118] = 0;
   out_3012278253601338580[119] = 0;
   out_3012278253601338580[120] = 0;
   out_3012278253601338580[121] = 0;
   out_3012278253601338580[122] = 0;
   out_3012278253601338580[123] = 0;
   out_3012278253601338580[124] = 0;
   out_3012278253601338580[125] = 0;
   out_3012278253601338580[126] = 0;
   out_3012278253601338580[127] = 0;
   out_3012278253601338580[128] = 0;
   out_3012278253601338580[129] = 0;
   out_3012278253601338580[130] = 0;
   out_3012278253601338580[131] = 0;
   out_3012278253601338580[132] = 0;
   out_3012278253601338580[133] = 1;
   out_3012278253601338580[134] = 0;
   out_3012278253601338580[135] = 0;
   out_3012278253601338580[136] = 0;
   out_3012278253601338580[137] = 0;
   out_3012278253601338580[138] = 0;
   out_3012278253601338580[139] = 0;
   out_3012278253601338580[140] = 0;
   out_3012278253601338580[141] = 0;
   out_3012278253601338580[142] = 0;
   out_3012278253601338580[143] = 0;
   out_3012278253601338580[144] = 0;
   out_3012278253601338580[145] = 0;
   out_3012278253601338580[146] = 0;
   out_3012278253601338580[147] = 0;
   out_3012278253601338580[148] = 0;
   out_3012278253601338580[149] = 0;
   out_3012278253601338580[150] = 0;
   out_3012278253601338580[151] = 0;
   out_3012278253601338580[152] = 1;
   out_3012278253601338580[153] = 0;
   out_3012278253601338580[154] = 0;
   out_3012278253601338580[155] = 0;
   out_3012278253601338580[156] = 0;
   out_3012278253601338580[157] = 0;
   out_3012278253601338580[158] = 0;
   out_3012278253601338580[159] = 0;
   out_3012278253601338580[160] = 0;
   out_3012278253601338580[161] = 0;
   out_3012278253601338580[162] = 0;
   out_3012278253601338580[163] = 0;
   out_3012278253601338580[164] = 0;
   out_3012278253601338580[165] = 0;
   out_3012278253601338580[166] = 0;
   out_3012278253601338580[167] = 0;
   out_3012278253601338580[168] = 0;
   out_3012278253601338580[169] = 0;
   out_3012278253601338580[170] = 0;
   out_3012278253601338580[171] = 1;
   out_3012278253601338580[172] = 0;
   out_3012278253601338580[173] = 0;
   out_3012278253601338580[174] = 0;
   out_3012278253601338580[175] = 0;
   out_3012278253601338580[176] = 0;
   out_3012278253601338580[177] = 0;
   out_3012278253601338580[178] = 0;
   out_3012278253601338580[179] = 0;
   out_3012278253601338580[180] = 0;
   out_3012278253601338580[181] = 0;
   out_3012278253601338580[182] = 0;
   out_3012278253601338580[183] = 0;
   out_3012278253601338580[184] = 0;
   out_3012278253601338580[185] = 0;
   out_3012278253601338580[186] = 0;
   out_3012278253601338580[187] = 0;
   out_3012278253601338580[188] = 0;
   out_3012278253601338580[189] = 0;
   out_3012278253601338580[190] = 1;
   out_3012278253601338580[191] = 0;
   out_3012278253601338580[192] = 0;
   out_3012278253601338580[193] = 0;
   out_3012278253601338580[194] = 0;
   out_3012278253601338580[195] = 0;
   out_3012278253601338580[196] = 0;
   out_3012278253601338580[197] = 0;
   out_3012278253601338580[198] = 0;
   out_3012278253601338580[199] = 0;
   out_3012278253601338580[200] = 0;
   out_3012278253601338580[201] = 0;
   out_3012278253601338580[202] = 0;
   out_3012278253601338580[203] = 0;
   out_3012278253601338580[204] = 0;
   out_3012278253601338580[205] = 0;
   out_3012278253601338580[206] = 0;
   out_3012278253601338580[207] = 0;
   out_3012278253601338580[208] = 0;
   out_3012278253601338580[209] = 1;
   out_3012278253601338580[210] = 0;
   out_3012278253601338580[211] = 0;
   out_3012278253601338580[212] = 0;
   out_3012278253601338580[213] = 0;
   out_3012278253601338580[214] = 0;
   out_3012278253601338580[215] = 0;
   out_3012278253601338580[216] = 0;
   out_3012278253601338580[217] = 0;
   out_3012278253601338580[218] = 0;
   out_3012278253601338580[219] = 0;
   out_3012278253601338580[220] = 0;
   out_3012278253601338580[221] = 0;
   out_3012278253601338580[222] = 0;
   out_3012278253601338580[223] = 0;
   out_3012278253601338580[224] = 0;
   out_3012278253601338580[225] = 0;
   out_3012278253601338580[226] = 0;
   out_3012278253601338580[227] = 0;
   out_3012278253601338580[228] = 1;
   out_3012278253601338580[229] = 0;
   out_3012278253601338580[230] = 0;
   out_3012278253601338580[231] = 0;
   out_3012278253601338580[232] = 0;
   out_3012278253601338580[233] = 0;
   out_3012278253601338580[234] = 0;
   out_3012278253601338580[235] = 0;
   out_3012278253601338580[236] = 0;
   out_3012278253601338580[237] = 0;
   out_3012278253601338580[238] = 0;
   out_3012278253601338580[239] = 0;
   out_3012278253601338580[240] = 0;
   out_3012278253601338580[241] = 0;
   out_3012278253601338580[242] = 0;
   out_3012278253601338580[243] = 0;
   out_3012278253601338580[244] = 0;
   out_3012278253601338580[245] = 0;
   out_3012278253601338580[246] = 0;
   out_3012278253601338580[247] = 1;
   out_3012278253601338580[248] = 0;
   out_3012278253601338580[249] = 0;
   out_3012278253601338580[250] = 0;
   out_3012278253601338580[251] = 0;
   out_3012278253601338580[252] = 0;
   out_3012278253601338580[253] = 0;
   out_3012278253601338580[254] = 0;
   out_3012278253601338580[255] = 0;
   out_3012278253601338580[256] = 0;
   out_3012278253601338580[257] = 0;
   out_3012278253601338580[258] = 0;
   out_3012278253601338580[259] = 0;
   out_3012278253601338580[260] = 0;
   out_3012278253601338580[261] = 0;
   out_3012278253601338580[262] = 0;
   out_3012278253601338580[263] = 0;
   out_3012278253601338580[264] = 0;
   out_3012278253601338580[265] = 0;
   out_3012278253601338580[266] = 1;
   out_3012278253601338580[267] = 0;
   out_3012278253601338580[268] = 0;
   out_3012278253601338580[269] = 0;
   out_3012278253601338580[270] = 0;
   out_3012278253601338580[271] = 0;
   out_3012278253601338580[272] = 0;
   out_3012278253601338580[273] = 0;
   out_3012278253601338580[274] = 0;
   out_3012278253601338580[275] = 0;
   out_3012278253601338580[276] = 0;
   out_3012278253601338580[277] = 0;
   out_3012278253601338580[278] = 0;
   out_3012278253601338580[279] = 0;
   out_3012278253601338580[280] = 0;
   out_3012278253601338580[281] = 0;
   out_3012278253601338580[282] = 0;
   out_3012278253601338580[283] = 0;
   out_3012278253601338580[284] = 0;
   out_3012278253601338580[285] = 1;
   out_3012278253601338580[286] = 0;
   out_3012278253601338580[287] = 0;
   out_3012278253601338580[288] = 0;
   out_3012278253601338580[289] = 0;
   out_3012278253601338580[290] = 0;
   out_3012278253601338580[291] = 0;
   out_3012278253601338580[292] = 0;
   out_3012278253601338580[293] = 0;
   out_3012278253601338580[294] = 0;
   out_3012278253601338580[295] = 0;
   out_3012278253601338580[296] = 0;
   out_3012278253601338580[297] = 0;
   out_3012278253601338580[298] = 0;
   out_3012278253601338580[299] = 0;
   out_3012278253601338580[300] = 0;
   out_3012278253601338580[301] = 0;
   out_3012278253601338580[302] = 0;
   out_3012278253601338580[303] = 0;
   out_3012278253601338580[304] = 1;
   out_3012278253601338580[305] = 0;
   out_3012278253601338580[306] = 0;
   out_3012278253601338580[307] = 0;
   out_3012278253601338580[308] = 0;
   out_3012278253601338580[309] = 0;
   out_3012278253601338580[310] = 0;
   out_3012278253601338580[311] = 0;
   out_3012278253601338580[312] = 0;
   out_3012278253601338580[313] = 0;
   out_3012278253601338580[314] = 0;
   out_3012278253601338580[315] = 0;
   out_3012278253601338580[316] = 0;
   out_3012278253601338580[317] = 0;
   out_3012278253601338580[318] = 0;
   out_3012278253601338580[319] = 0;
   out_3012278253601338580[320] = 0;
   out_3012278253601338580[321] = 0;
   out_3012278253601338580[322] = 0;
   out_3012278253601338580[323] = 1;
}
void h_4(double *state, double *unused, double *out_3783799793681473477) {
   out_3783799793681473477[0] = state[6] + state[9];
   out_3783799793681473477[1] = state[7] + state[10];
   out_3783799793681473477[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_4876373892055604033) {
   out_4876373892055604033[0] = 0;
   out_4876373892055604033[1] = 0;
   out_4876373892055604033[2] = 0;
   out_4876373892055604033[3] = 0;
   out_4876373892055604033[4] = 0;
   out_4876373892055604033[5] = 0;
   out_4876373892055604033[6] = 1;
   out_4876373892055604033[7] = 0;
   out_4876373892055604033[8] = 0;
   out_4876373892055604033[9] = 1;
   out_4876373892055604033[10] = 0;
   out_4876373892055604033[11] = 0;
   out_4876373892055604033[12] = 0;
   out_4876373892055604033[13] = 0;
   out_4876373892055604033[14] = 0;
   out_4876373892055604033[15] = 0;
   out_4876373892055604033[16] = 0;
   out_4876373892055604033[17] = 0;
   out_4876373892055604033[18] = 0;
   out_4876373892055604033[19] = 0;
   out_4876373892055604033[20] = 0;
   out_4876373892055604033[21] = 0;
   out_4876373892055604033[22] = 0;
   out_4876373892055604033[23] = 0;
   out_4876373892055604033[24] = 0;
   out_4876373892055604033[25] = 1;
   out_4876373892055604033[26] = 0;
   out_4876373892055604033[27] = 0;
   out_4876373892055604033[28] = 1;
   out_4876373892055604033[29] = 0;
   out_4876373892055604033[30] = 0;
   out_4876373892055604033[31] = 0;
   out_4876373892055604033[32] = 0;
   out_4876373892055604033[33] = 0;
   out_4876373892055604033[34] = 0;
   out_4876373892055604033[35] = 0;
   out_4876373892055604033[36] = 0;
   out_4876373892055604033[37] = 0;
   out_4876373892055604033[38] = 0;
   out_4876373892055604033[39] = 0;
   out_4876373892055604033[40] = 0;
   out_4876373892055604033[41] = 0;
   out_4876373892055604033[42] = 0;
   out_4876373892055604033[43] = 0;
   out_4876373892055604033[44] = 1;
   out_4876373892055604033[45] = 0;
   out_4876373892055604033[46] = 0;
   out_4876373892055604033[47] = 1;
   out_4876373892055604033[48] = 0;
   out_4876373892055604033[49] = 0;
   out_4876373892055604033[50] = 0;
   out_4876373892055604033[51] = 0;
   out_4876373892055604033[52] = 0;
   out_4876373892055604033[53] = 0;
}
void h_10(double *state, double *unused, double *out_8293643465440972551) {
   out_8293643465440972551[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_8293643465440972551[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_8293643465440972551[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_1235019646352588323) {
   out_1235019646352588323[0] = 0;
   out_1235019646352588323[1] = 9.8100000000000005*cos(state[1]);
   out_1235019646352588323[2] = 0;
   out_1235019646352588323[3] = 0;
   out_1235019646352588323[4] = -state[8];
   out_1235019646352588323[5] = state[7];
   out_1235019646352588323[6] = 0;
   out_1235019646352588323[7] = state[5];
   out_1235019646352588323[8] = -state[4];
   out_1235019646352588323[9] = 0;
   out_1235019646352588323[10] = 0;
   out_1235019646352588323[11] = 0;
   out_1235019646352588323[12] = 1;
   out_1235019646352588323[13] = 0;
   out_1235019646352588323[14] = 0;
   out_1235019646352588323[15] = 1;
   out_1235019646352588323[16] = 0;
   out_1235019646352588323[17] = 0;
   out_1235019646352588323[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_1235019646352588323[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_1235019646352588323[20] = 0;
   out_1235019646352588323[21] = state[8];
   out_1235019646352588323[22] = 0;
   out_1235019646352588323[23] = -state[6];
   out_1235019646352588323[24] = -state[5];
   out_1235019646352588323[25] = 0;
   out_1235019646352588323[26] = state[3];
   out_1235019646352588323[27] = 0;
   out_1235019646352588323[28] = 0;
   out_1235019646352588323[29] = 0;
   out_1235019646352588323[30] = 0;
   out_1235019646352588323[31] = 1;
   out_1235019646352588323[32] = 0;
   out_1235019646352588323[33] = 0;
   out_1235019646352588323[34] = 1;
   out_1235019646352588323[35] = 0;
   out_1235019646352588323[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_1235019646352588323[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_1235019646352588323[38] = 0;
   out_1235019646352588323[39] = -state[7];
   out_1235019646352588323[40] = state[6];
   out_1235019646352588323[41] = 0;
   out_1235019646352588323[42] = state[4];
   out_1235019646352588323[43] = -state[3];
   out_1235019646352588323[44] = 0;
   out_1235019646352588323[45] = 0;
   out_1235019646352588323[46] = 0;
   out_1235019646352588323[47] = 0;
   out_1235019646352588323[48] = 0;
   out_1235019646352588323[49] = 0;
   out_1235019646352588323[50] = 1;
   out_1235019646352588323[51] = 0;
   out_1235019646352588323[52] = 0;
   out_1235019646352588323[53] = 1;
}
void h_13(double *state, double *unused, double *out_3643932943635068476) {
   out_3643932943635068476[0] = state[3];
   out_3643932943635068476[1] = state[4];
   out_3643932943635068476[2] = state[5];
}
void H_13(double *state, double *unused, double *out_1664100066723271232) {
   out_1664100066723271232[0] = 0;
   out_1664100066723271232[1] = 0;
   out_1664100066723271232[2] = 0;
   out_1664100066723271232[3] = 1;
   out_1664100066723271232[4] = 0;
   out_1664100066723271232[5] = 0;
   out_1664100066723271232[6] = 0;
   out_1664100066723271232[7] = 0;
   out_1664100066723271232[8] = 0;
   out_1664100066723271232[9] = 0;
   out_1664100066723271232[10] = 0;
   out_1664100066723271232[11] = 0;
   out_1664100066723271232[12] = 0;
   out_1664100066723271232[13] = 0;
   out_1664100066723271232[14] = 0;
   out_1664100066723271232[15] = 0;
   out_1664100066723271232[16] = 0;
   out_1664100066723271232[17] = 0;
   out_1664100066723271232[18] = 0;
   out_1664100066723271232[19] = 0;
   out_1664100066723271232[20] = 0;
   out_1664100066723271232[21] = 0;
   out_1664100066723271232[22] = 1;
   out_1664100066723271232[23] = 0;
   out_1664100066723271232[24] = 0;
   out_1664100066723271232[25] = 0;
   out_1664100066723271232[26] = 0;
   out_1664100066723271232[27] = 0;
   out_1664100066723271232[28] = 0;
   out_1664100066723271232[29] = 0;
   out_1664100066723271232[30] = 0;
   out_1664100066723271232[31] = 0;
   out_1664100066723271232[32] = 0;
   out_1664100066723271232[33] = 0;
   out_1664100066723271232[34] = 0;
   out_1664100066723271232[35] = 0;
   out_1664100066723271232[36] = 0;
   out_1664100066723271232[37] = 0;
   out_1664100066723271232[38] = 0;
   out_1664100066723271232[39] = 0;
   out_1664100066723271232[40] = 0;
   out_1664100066723271232[41] = 1;
   out_1664100066723271232[42] = 0;
   out_1664100066723271232[43] = 0;
   out_1664100066723271232[44] = 0;
   out_1664100066723271232[45] = 0;
   out_1664100066723271232[46] = 0;
   out_1664100066723271232[47] = 0;
   out_1664100066723271232[48] = 0;
   out_1664100066723271232[49] = 0;
   out_1664100066723271232[50] = 0;
   out_1664100066723271232[51] = 0;
   out_1664100066723271232[52] = 0;
   out_1664100066723271232[53] = 0;
}
void h_14(double *state, double *unused, double *out_214268284099655683) {
   out_214268284099655683[0] = state[6];
   out_214268284099655683[1] = state[7];
   out_214268284099655683[2] = state[8];
}
void H_14(double *state, double *unused, double *out_913133035716119504) {
   out_913133035716119504[0] = 0;
   out_913133035716119504[1] = 0;
   out_913133035716119504[2] = 0;
   out_913133035716119504[3] = 0;
   out_913133035716119504[4] = 0;
   out_913133035716119504[5] = 0;
   out_913133035716119504[6] = 1;
   out_913133035716119504[7] = 0;
   out_913133035716119504[8] = 0;
   out_913133035716119504[9] = 0;
   out_913133035716119504[10] = 0;
   out_913133035716119504[11] = 0;
   out_913133035716119504[12] = 0;
   out_913133035716119504[13] = 0;
   out_913133035716119504[14] = 0;
   out_913133035716119504[15] = 0;
   out_913133035716119504[16] = 0;
   out_913133035716119504[17] = 0;
   out_913133035716119504[18] = 0;
   out_913133035716119504[19] = 0;
   out_913133035716119504[20] = 0;
   out_913133035716119504[21] = 0;
   out_913133035716119504[22] = 0;
   out_913133035716119504[23] = 0;
   out_913133035716119504[24] = 0;
   out_913133035716119504[25] = 1;
   out_913133035716119504[26] = 0;
   out_913133035716119504[27] = 0;
   out_913133035716119504[28] = 0;
   out_913133035716119504[29] = 0;
   out_913133035716119504[30] = 0;
   out_913133035716119504[31] = 0;
   out_913133035716119504[32] = 0;
   out_913133035716119504[33] = 0;
   out_913133035716119504[34] = 0;
   out_913133035716119504[35] = 0;
   out_913133035716119504[36] = 0;
   out_913133035716119504[37] = 0;
   out_913133035716119504[38] = 0;
   out_913133035716119504[39] = 0;
   out_913133035716119504[40] = 0;
   out_913133035716119504[41] = 0;
   out_913133035716119504[42] = 0;
   out_913133035716119504[43] = 0;
   out_913133035716119504[44] = 1;
   out_913133035716119504[45] = 0;
   out_913133035716119504[46] = 0;
   out_913133035716119504[47] = 0;
   out_913133035716119504[48] = 0;
   out_913133035716119504[49] = 0;
   out_913133035716119504[50] = 0;
   out_913133035716119504[51] = 0;
   out_913133035716119504[52] = 0;
   out_913133035716119504[53] = 0;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_4, H_4, NULL, in_z, in_R, in_ea, MAHA_THRESH_4);
}
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_10, H_10, NULL, in_z, in_R, in_ea, MAHA_THRESH_10);
}
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_13, H_13, NULL, in_z, in_R, in_ea, MAHA_THRESH_13);
}
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_14, H_14, NULL, in_z, in_R, in_ea, MAHA_THRESH_14);
}
void pose_err_fun(double *nom_x, double *delta_x, double *out_1751778352317135579) {
  err_fun(nom_x, delta_x, out_1751778352317135579);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_529235350201985894) {
  inv_err_fun(nom_x, true_x, out_529235350201985894);
}
void pose_H_mod_fun(double *state, double *out_4557385761740263091) {
  H_mod_fun(state, out_4557385761740263091);
}
void pose_f_fun(double *state, double dt, double *out_5260140527280811985) {
  f_fun(state,  dt, out_5260140527280811985);
}
void pose_F_fun(double *state, double dt, double *out_3012278253601338580) {
  F_fun(state,  dt, out_3012278253601338580);
}
void pose_h_4(double *state, double *unused, double *out_3783799793681473477) {
  h_4(state, unused, out_3783799793681473477);
}
void pose_H_4(double *state, double *unused, double *out_4876373892055604033) {
  H_4(state, unused, out_4876373892055604033);
}
void pose_h_10(double *state, double *unused, double *out_8293643465440972551) {
  h_10(state, unused, out_8293643465440972551);
}
void pose_H_10(double *state, double *unused, double *out_1235019646352588323) {
  H_10(state, unused, out_1235019646352588323);
}
void pose_h_13(double *state, double *unused, double *out_3643932943635068476) {
  h_13(state, unused, out_3643932943635068476);
}
void pose_H_13(double *state, double *unused, double *out_1664100066723271232) {
  H_13(state, unused, out_1664100066723271232);
}
void pose_h_14(double *state, double *unused, double *out_214268284099655683) {
  h_14(state, unused, out_214268284099655683);
}
void pose_H_14(double *state, double *unused, double *out_913133035716119504) {
  H_14(state, unused, out_913133035716119504);
}
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
}

const EKF pose = {
  .name = "pose",
  .kinds = { 4, 10, 13, 14 },
  .feature_kinds = {  },
  .f_fun = pose_f_fun,
  .F_fun = pose_F_fun,
  .err_fun = pose_err_fun,
  .inv_err_fun = pose_inv_err_fun,
  .H_mod_fun = pose_H_mod_fun,
  .predict = pose_predict,
  .hs = {
    { 4, pose_h_4 },
    { 10, pose_h_10 },
    { 13, pose_h_13 },
    { 14, pose_h_14 },
  },
  .Hs = {
    { 4, pose_H_4 },
    { 10, pose_H_10 },
    { 13, pose_H_13 },
    { 14, pose_H_14 },
  },
  .updates = {
    { 4, pose_update_4 },
    { 10, pose_update_10 },
    { 13, pose_update_13 },
    { 14, pose_update_14 },
  },
  .Hes = {
  },
  .sets = {
  },
  .extra_routines = {
  },
};

ekf_lib_init(pose)
