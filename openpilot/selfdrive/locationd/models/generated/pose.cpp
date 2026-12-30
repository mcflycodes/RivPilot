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
void err_fun(double *nom_x, double *delta_x, double *out_1930916094206653474) {
   out_1930916094206653474[0] = delta_x[0] + nom_x[0];
   out_1930916094206653474[1] = delta_x[1] + nom_x[1];
   out_1930916094206653474[2] = delta_x[2] + nom_x[2];
   out_1930916094206653474[3] = delta_x[3] + nom_x[3];
   out_1930916094206653474[4] = delta_x[4] + nom_x[4];
   out_1930916094206653474[5] = delta_x[5] + nom_x[5];
   out_1930916094206653474[6] = delta_x[6] + nom_x[6];
   out_1930916094206653474[7] = delta_x[7] + nom_x[7];
   out_1930916094206653474[8] = delta_x[8] + nom_x[8];
   out_1930916094206653474[9] = delta_x[9] + nom_x[9];
   out_1930916094206653474[10] = delta_x[10] + nom_x[10];
   out_1930916094206653474[11] = delta_x[11] + nom_x[11];
   out_1930916094206653474[12] = delta_x[12] + nom_x[12];
   out_1930916094206653474[13] = delta_x[13] + nom_x[13];
   out_1930916094206653474[14] = delta_x[14] + nom_x[14];
   out_1930916094206653474[15] = delta_x[15] + nom_x[15];
   out_1930916094206653474[16] = delta_x[16] + nom_x[16];
   out_1930916094206653474[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_4239099405017023164) {
   out_4239099405017023164[0] = -nom_x[0] + true_x[0];
   out_4239099405017023164[1] = -nom_x[1] + true_x[1];
   out_4239099405017023164[2] = -nom_x[2] + true_x[2];
   out_4239099405017023164[3] = -nom_x[3] + true_x[3];
   out_4239099405017023164[4] = -nom_x[4] + true_x[4];
   out_4239099405017023164[5] = -nom_x[5] + true_x[5];
   out_4239099405017023164[6] = -nom_x[6] + true_x[6];
   out_4239099405017023164[7] = -nom_x[7] + true_x[7];
   out_4239099405017023164[8] = -nom_x[8] + true_x[8];
   out_4239099405017023164[9] = -nom_x[9] + true_x[9];
   out_4239099405017023164[10] = -nom_x[10] + true_x[10];
   out_4239099405017023164[11] = -nom_x[11] + true_x[11];
   out_4239099405017023164[12] = -nom_x[12] + true_x[12];
   out_4239099405017023164[13] = -nom_x[13] + true_x[13];
   out_4239099405017023164[14] = -nom_x[14] + true_x[14];
   out_4239099405017023164[15] = -nom_x[15] + true_x[15];
   out_4239099405017023164[16] = -nom_x[16] + true_x[16];
   out_4239099405017023164[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_2674579481494919993) {
   out_2674579481494919993[0] = 1.0;
   out_2674579481494919993[1] = 0.0;
   out_2674579481494919993[2] = 0.0;
   out_2674579481494919993[3] = 0.0;
   out_2674579481494919993[4] = 0.0;
   out_2674579481494919993[5] = 0.0;
   out_2674579481494919993[6] = 0.0;
   out_2674579481494919993[7] = 0.0;
   out_2674579481494919993[8] = 0.0;
   out_2674579481494919993[9] = 0.0;
   out_2674579481494919993[10] = 0.0;
   out_2674579481494919993[11] = 0.0;
   out_2674579481494919993[12] = 0.0;
   out_2674579481494919993[13] = 0.0;
   out_2674579481494919993[14] = 0.0;
   out_2674579481494919993[15] = 0.0;
   out_2674579481494919993[16] = 0.0;
   out_2674579481494919993[17] = 0.0;
   out_2674579481494919993[18] = 0.0;
   out_2674579481494919993[19] = 1.0;
   out_2674579481494919993[20] = 0.0;
   out_2674579481494919993[21] = 0.0;
   out_2674579481494919993[22] = 0.0;
   out_2674579481494919993[23] = 0.0;
   out_2674579481494919993[24] = 0.0;
   out_2674579481494919993[25] = 0.0;
   out_2674579481494919993[26] = 0.0;
   out_2674579481494919993[27] = 0.0;
   out_2674579481494919993[28] = 0.0;
   out_2674579481494919993[29] = 0.0;
   out_2674579481494919993[30] = 0.0;
   out_2674579481494919993[31] = 0.0;
   out_2674579481494919993[32] = 0.0;
   out_2674579481494919993[33] = 0.0;
   out_2674579481494919993[34] = 0.0;
   out_2674579481494919993[35] = 0.0;
   out_2674579481494919993[36] = 0.0;
   out_2674579481494919993[37] = 0.0;
   out_2674579481494919993[38] = 1.0;
   out_2674579481494919993[39] = 0.0;
   out_2674579481494919993[40] = 0.0;
   out_2674579481494919993[41] = 0.0;
   out_2674579481494919993[42] = 0.0;
   out_2674579481494919993[43] = 0.0;
   out_2674579481494919993[44] = 0.0;
   out_2674579481494919993[45] = 0.0;
   out_2674579481494919993[46] = 0.0;
   out_2674579481494919993[47] = 0.0;
   out_2674579481494919993[48] = 0.0;
   out_2674579481494919993[49] = 0.0;
   out_2674579481494919993[50] = 0.0;
   out_2674579481494919993[51] = 0.0;
   out_2674579481494919993[52] = 0.0;
   out_2674579481494919993[53] = 0.0;
   out_2674579481494919993[54] = 0.0;
   out_2674579481494919993[55] = 0.0;
   out_2674579481494919993[56] = 0.0;
   out_2674579481494919993[57] = 1.0;
   out_2674579481494919993[58] = 0.0;
   out_2674579481494919993[59] = 0.0;
   out_2674579481494919993[60] = 0.0;
   out_2674579481494919993[61] = 0.0;
   out_2674579481494919993[62] = 0.0;
   out_2674579481494919993[63] = 0.0;
   out_2674579481494919993[64] = 0.0;
   out_2674579481494919993[65] = 0.0;
   out_2674579481494919993[66] = 0.0;
   out_2674579481494919993[67] = 0.0;
   out_2674579481494919993[68] = 0.0;
   out_2674579481494919993[69] = 0.0;
   out_2674579481494919993[70] = 0.0;
   out_2674579481494919993[71] = 0.0;
   out_2674579481494919993[72] = 0.0;
   out_2674579481494919993[73] = 0.0;
   out_2674579481494919993[74] = 0.0;
   out_2674579481494919993[75] = 0.0;
   out_2674579481494919993[76] = 1.0;
   out_2674579481494919993[77] = 0.0;
   out_2674579481494919993[78] = 0.0;
   out_2674579481494919993[79] = 0.0;
   out_2674579481494919993[80] = 0.0;
   out_2674579481494919993[81] = 0.0;
   out_2674579481494919993[82] = 0.0;
   out_2674579481494919993[83] = 0.0;
   out_2674579481494919993[84] = 0.0;
   out_2674579481494919993[85] = 0.0;
   out_2674579481494919993[86] = 0.0;
   out_2674579481494919993[87] = 0.0;
   out_2674579481494919993[88] = 0.0;
   out_2674579481494919993[89] = 0.0;
   out_2674579481494919993[90] = 0.0;
   out_2674579481494919993[91] = 0.0;
   out_2674579481494919993[92] = 0.0;
   out_2674579481494919993[93] = 0.0;
   out_2674579481494919993[94] = 0.0;
   out_2674579481494919993[95] = 1.0;
   out_2674579481494919993[96] = 0.0;
   out_2674579481494919993[97] = 0.0;
   out_2674579481494919993[98] = 0.0;
   out_2674579481494919993[99] = 0.0;
   out_2674579481494919993[100] = 0.0;
   out_2674579481494919993[101] = 0.0;
   out_2674579481494919993[102] = 0.0;
   out_2674579481494919993[103] = 0.0;
   out_2674579481494919993[104] = 0.0;
   out_2674579481494919993[105] = 0.0;
   out_2674579481494919993[106] = 0.0;
   out_2674579481494919993[107] = 0.0;
   out_2674579481494919993[108] = 0.0;
   out_2674579481494919993[109] = 0.0;
   out_2674579481494919993[110] = 0.0;
   out_2674579481494919993[111] = 0.0;
   out_2674579481494919993[112] = 0.0;
   out_2674579481494919993[113] = 0.0;
   out_2674579481494919993[114] = 1.0;
   out_2674579481494919993[115] = 0.0;
   out_2674579481494919993[116] = 0.0;
   out_2674579481494919993[117] = 0.0;
   out_2674579481494919993[118] = 0.0;
   out_2674579481494919993[119] = 0.0;
   out_2674579481494919993[120] = 0.0;
   out_2674579481494919993[121] = 0.0;
   out_2674579481494919993[122] = 0.0;
   out_2674579481494919993[123] = 0.0;
   out_2674579481494919993[124] = 0.0;
   out_2674579481494919993[125] = 0.0;
   out_2674579481494919993[126] = 0.0;
   out_2674579481494919993[127] = 0.0;
   out_2674579481494919993[128] = 0.0;
   out_2674579481494919993[129] = 0.0;
   out_2674579481494919993[130] = 0.0;
   out_2674579481494919993[131] = 0.0;
   out_2674579481494919993[132] = 0.0;
   out_2674579481494919993[133] = 1.0;
   out_2674579481494919993[134] = 0.0;
   out_2674579481494919993[135] = 0.0;
   out_2674579481494919993[136] = 0.0;
   out_2674579481494919993[137] = 0.0;
   out_2674579481494919993[138] = 0.0;
   out_2674579481494919993[139] = 0.0;
   out_2674579481494919993[140] = 0.0;
   out_2674579481494919993[141] = 0.0;
   out_2674579481494919993[142] = 0.0;
   out_2674579481494919993[143] = 0.0;
   out_2674579481494919993[144] = 0.0;
   out_2674579481494919993[145] = 0.0;
   out_2674579481494919993[146] = 0.0;
   out_2674579481494919993[147] = 0.0;
   out_2674579481494919993[148] = 0.0;
   out_2674579481494919993[149] = 0.0;
   out_2674579481494919993[150] = 0.0;
   out_2674579481494919993[151] = 0.0;
   out_2674579481494919993[152] = 1.0;
   out_2674579481494919993[153] = 0.0;
   out_2674579481494919993[154] = 0.0;
   out_2674579481494919993[155] = 0.0;
   out_2674579481494919993[156] = 0.0;
   out_2674579481494919993[157] = 0.0;
   out_2674579481494919993[158] = 0.0;
   out_2674579481494919993[159] = 0.0;
   out_2674579481494919993[160] = 0.0;
   out_2674579481494919993[161] = 0.0;
   out_2674579481494919993[162] = 0.0;
   out_2674579481494919993[163] = 0.0;
   out_2674579481494919993[164] = 0.0;
   out_2674579481494919993[165] = 0.0;
   out_2674579481494919993[166] = 0.0;
   out_2674579481494919993[167] = 0.0;
   out_2674579481494919993[168] = 0.0;
   out_2674579481494919993[169] = 0.0;
   out_2674579481494919993[170] = 0.0;
   out_2674579481494919993[171] = 1.0;
   out_2674579481494919993[172] = 0.0;
   out_2674579481494919993[173] = 0.0;
   out_2674579481494919993[174] = 0.0;
   out_2674579481494919993[175] = 0.0;
   out_2674579481494919993[176] = 0.0;
   out_2674579481494919993[177] = 0.0;
   out_2674579481494919993[178] = 0.0;
   out_2674579481494919993[179] = 0.0;
   out_2674579481494919993[180] = 0.0;
   out_2674579481494919993[181] = 0.0;
   out_2674579481494919993[182] = 0.0;
   out_2674579481494919993[183] = 0.0;
   out_2674579481494919993[184] = 0.0;
   out_2674579481494919993[185] = 0.0;
   out_2674579481494919993[186] = 0.0;
   out_2674579481494919993[187] = 0.0;
   out_2674579481494919993[188] = 0.0;
   out_2674579481494919993[189] = 0.0;
   out_2674579481494919993[190] = 1.0;
   out_2674579481494919993[191] = 0.0;
   out_2674579481494919993[192] = 0.0;
   out_2674579481494919993[193] = 0.0;
   out_2674579481494919993[194] = 0.0;
   out_2674579481494919993[195] = 0.0;
   out_2674579481494919993[196] = 0.0;
   out_2674579481494919993[197] = 0.0;
   out_2674579481494919993[198] = 0.0;
   out_2674579481494919993[199] = 0.0;
   out_2674579481494919993[200] = 0.0;
   out_2674579481494919993[201] = 0.0;
   out_2674579481494919993[202] = 0.0;
   out_2674579481494919993[203] = 0.0;
   out_2674579481494919993[204] = 0.0;
   out_2674579481494919993[205] = 0.0;
   out_2674579481494919993[206] = 0.0;
   out_2674579481494919993[207] = 0.0;
   out_2674579481494919993[208] = 0.0;
   out_2674579481494919993[209] = 1.0;
   out_2674579481494919993[210] = 0.0;
   out_2674579481494919993[211] = 0.0;
   out_2674579481494919993[212] = 0.0;
   out_2674579481494919993[213] = 0.0;
   out_2674579481494919993[214] = 0.0;
   out_2674579481494919993[215] = 0.0;
   out_2674579481494919993[216] = 0.0;
   out_2674579481494919993[217] = 0.0;
   out_2674579481494919993[218] = 0.0;
   out_2674579481494919993[219] = 0.0;
   out_2674579481494919993[220] = 0.0;
   out_2674579481494919993[221] = 0.0;
   out_2674579481494919993[222] = 0.0;
   out_2674579481494919993[223] = 0.0;
   out_2674579481494919993[224] = 0.0;
   out_2674579481494919993[225] = 0.0;
   out_2674579481494919993[226] = 0.0;
   out_2674579481494919993[227] = 0.0;
   out_2674579481494919993[228] = 1.0;
   out_2674579481494919993[229] = 0.0;
   out_2674579481494919993[230] = 0.0;
   out_2674579481494919993[231] = 0.0;
   out_2674579481494919993[232] = 0.0;
   out_2674579481494919993[233] = 0.0;
   out_2674579481494919993[234] = 0.0;
   out_2674579481494919993[235] = 0.0;
   out_2674579481494919993[236] = 0.0;
   out_2674579481494919993[237] = 0.0;
   out_2674579481494919993[238] = 0.0;
   out_2674579481494919993[239] = 0.0;
   out_2674579481494919993[240] = 0.0;
   out_2674579481494919993[241] = 0.0;
   out_2674579481494919993[242] = 0.0;
   out_2674579481494919993[243] = 0.0;
   out_2674579481494919993[244] = 0.0;
   out_2674579481494919993[245] = 0.0;
   out_2674579481494919993[246] = 0.0;
   out_2674579481494919993[247] = 1.0;
   out_2674579481494919993[248] = 0.0;
   out_2674579481494919993[249] = 0.0;
   out_2674579481494919993[250] = 0.0;
   out_2674579481494919993[251] = 0.0;
   out_2674579481494919993[252] = 0.0;
   out_2674579481494919993[253] = 0.0;
   out_2674579481494919993[254] = 0.0;
   out_2674579481494919993[255] = 0.0;
   out_2674579481494919993[256] = 0.0;
   out_2674579481494919993[257] = 0.0;
   out_2674579481494919993[258] = 0.0;
   out_2674579481494919993[259] = 0.0;
   out_2674579481494919993[260] = 0.0;
   out_2674579481494919993[261] = 0.0;
   out_2674579481494919993[262] = 0.0;
   out_2674579481494919993[263] = 0.0;
   out_2674579481494919993[264] = 0.0;
   out_2674579481494919993[265] = 0.0;
   out_2674579481494919993[266] = 1.0;
   out_2674579481494919993[267] = 0.0;
   out_2674579481494919993[268] = 0.0;
   out_2674579481494919993[269] = 0.0;
   out_2674579481494919993[270] = 0.0;
   out_2674579481494919993[271] = 0.0;
   out_2674579481494919993[272] = 0.0;
   out_2674579481494919993[273] = 0.0;
   out_2674579481494919993[274] = 0.0;
   out_2674579481494919993[275] = 0.0;
   out_2674579481494919993[276] = 0.0;
   out_2674579481494919993[277] = 0.0;
   out_2674579481494919993[278] = 0.0;
   out_2674579481494919993[279] = 0.0;
   out_2674579481494919993[280] = 0.0;
   out_2674579481494919993[281] = 0.0;
   out_2674579481494919993[282] = 0.0;
   out_2674579481494919993[283] = 0.0;
   out_2674579481494919993[284] = 0.0;
   out_2674579481494919993[285] = 1.0;
   out_2674579481494919993[286] = 0.0;
   out_2674579481494919993[287] = 0.0;
   out_2674579481494919993[288] = 0.0;
   out_2674579481494919993[289] = 0.0;
   out_2674579481494919993[290] = 0.0;
   out_2674579481494919993[291] = 0.0;
   out_2674579481494919993[292] = 0.0;
   out_2674579481494919993[293] = 0.0;
   out_2674579481494919993[294] = 0.0;
   out_2674579481494919993[295] = 0.0;
   out_2674579481494919993[296] = 0.0;
   out_2674579481494919993[297] = 0.0;
   out_2674579481494919993[298] = 0.0;
   out_2674579481494919993[299] = 0.0;
   out_2674579481494919993[300] = 0.0;
   out_2674579481494919993[301] = 0.0;
   out_2674579481494919993[302] = 0.0;
   out_2674579481494919993[303] = 0.0;
   out_2674579481494919993[304] = 1.0;
   out_2674579481494919993[305] = 0.0;
   out_2674579481494919993[306] = 0.0;
   out_2674579481494919993[307] = 0.0;
   out_2674579481494919993[308] = 0.0;
   out_2674579481494919993[309] = 0.0;
   out_2674579481494919993[310] = 0.0;
   out_2674579481494919993[311] = 0.0;
   out_2674579481494919993[312] = 0.0;
   out_2674579481494919993[313] = 0.0;
   out_2674579481494919993[314] = 0.0;
   out_2674579481494919993[315] = 0.0;
   out_2674579481494919993[316] = 0.0;
   out_2674579481494919993[317] = 0.0;
   out_2674579481494919993[318] = 0.0;
   out_2674579481494919993[319] = 0.0;
   out_2674579481494919993[320] = 0.0;
   out_2674579481494919993[321] = 0.0;
   out_2674579481494919993[322] = 0.0;
   out_2674579481494919993[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_4531956068230545920) {
   out_4531956068230545920[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_4531956068230545920[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_4531956068230545920[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_4531956068230545920[3] = dt*state[12] + state[3];
   out_4531956068230545920[4] = dt*state[13] + state[4];
   out_4531956068230545920[5] = dt*state[14] + state[5];
   out_4531956068230545920[6] = state[6];
   out_4531956068230545920[7] = state[7];
   out_4531956068230545920[8] = state[8];
   out_4531956068230545920[9] = state[9];
   out_4531956068230545920[10] = state[10];
   out_4531956068230545920[11] = state[11];
   out_4531956068230545920[12] = state[12];
   out_4531956068230545920[13] = state[13];
   out_4531956068230545920[14] = state[14];
   out_4531956068230545920[15] = state[15];
   out_4531956068230545920[16] = state[16];
   out_4531956068230545920[17] = state[17];
}
void F_fun(double *state, double dt, double *out_8442554896767153927) {
   out_8442554896767153927[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8442554896767153927[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8442554896767153927[2] = 0;
   out_8442554896767153927[3] = 0;
   out_8442554896767153927[4] = 0;
   out_8442554896767153927[5] = 0;
   out_8442554896767153927[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8442554896767153927[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8442554896767153927[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8442554896767153927[9] = 0;
   out_8442554896767153927[10] = 0;
   out_8442554896767153927[11] = 0;
   out_8442554896767153927[12] = 0;
   out_8442554896767153927[13] = 0;
   out_8442554896767153927[14] = 0;
   out_8442554896767153927[15] = 0;
   out_8442554896767153927[16] = 0;
   out_8442554896767153927[17] = 0;
   out_8442554896767153927[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8442554896767153927[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8442554896767153927[20] = 0;
   out_8442554896767153927[21] = 0;
   out_8442554896767153927[22] = 0;
   out_8442554896767153927[23] = 0;
   out_8442554896767153927[24] = 0;
   out_8442554896767153927[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8442554896767153927[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8442554896767153927[27] = 0;
   out_8442554896767153927[28] = 0;
   out_8442554896767153927[29] = 0;
   out_8442554896767153927[30] = 0;
   out_8442554896767153927[31] = 0;
   out_8442554896767153927[32] = 0;
   out_8442554896767153927[33] = 0;
   out_8442554896767153927[34] = 0;
   out_8442554896767153927[35] = 0;
   out_8442554896767153927[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8442554896767153927[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8442554896767153927[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8442554896767153927[39] = 0;
   out_8442554896767153927[40] = 0;
   out_8442554896767153927[41] = 0;
   out_8442554896767153927[42] = 0;
   out_8442554896767153927[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8442554896767153927[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8442554896767153927[45] = 0;
   out_8442554896767153927[46] = 0;
   out_8442554896767153927[47] = 0;
   out_8442554896767153927[48] = 0;
   out_8442554896767153927[49] = 0;
   out_8442554896767153927[50] = 0;
   out_8442554896767153927[51] = 0;
   out_8442554896767153927[52] = 0;
   out_8442554896767153927[53] = 0;
   out_8442554896767153927[54] = 0;
   out_8442554896767153927[55] = 0;
   out_8442554896767153927[56] = 0;
   out_8442554896767153927[57] = 1;
   out_8442554896767153927[58] = 0;
   out_8442554896767153927[59] = 0;
   out_8442554896767153927[60] = 0;
   out_8442554896767153927[61] = 0;
   out_8442554896767153927[62] = 0;
   out_8442554896767153927[63] = 0;
   out_8442554896767153927[64] = 0;
   out_8442554896767153927[65] = 0;
   out_8442554896767153927[66] = dt;
   out_8442554896767153927[67] = 0;
   out_8442554896767153927[68] = 0;
   out_8442554896767153927[69] = 0;
   out_8442554896767153927[70] = 0;
   out_8442554896767153927[71] = 0;
   out_8442554896767153927[72] = 0;
   out_8442554896767153927[73] = 0;
   out_8442554896767153927[74] = 0;
   out_8442554896767153927[75] = 0;
   out_8442554896767153927[76] = 1;
   out_8442554896767153927[77] = 0;
   out_8442554896767153927[78] = 0;
   out_8442554896767153927[79] = 0;
   out_8442554896767153927[80] = 0;
   out_8442554896767153927[81] = 0;
   out_8442554896767153927[82] = 0;
   out_8442554896767153927[83] = 0;
   out_8442554896767153927[84] = 0;
   out_8442554896767153927[85] = dt;
   out_8442554896767153927[86] = 0;
   out_8442554896767153927[87] = 0;
   out_8442554896767153927[88] = 0;
   out_8442554896767153927[89] = 0;
   out_8442554896767153927[90] = 0;
   out_8442554896767153927[91] = 0;
   out_8442554896767153927[92] = 0;
   out_8442554896767153927[93] = 0;
   out_8442554896767153927[94] = 0;
   out_8442554896767153927[95] = 1;
   out_8442554896767153927[96] = 0;
   out_8442554896767153927[97] = 0;
   out_8442554896767153927[98] = 0;
   out_8442554896767153927[99] = 0;
   out_8442554896767153927[100] = 0;
   out_8442554896767153927[101] = 0;
   out_8442554896767153927[102] = 0;
   out_8442554896767153927[103] = 0;
   out_8442554896767153927[104] = dt;
   out_8442554896767153927[105] = 0;
   out_8442554896767153927[106] = 0;
   out_8442554896767153927[107] = 0;
   out_8442554896767153927[108] = 0;
   out_8442554896767153927[109] = 0;
   out_8442554896767153927[110] = 0;
   out_8442554896767153927[111] = 0;
   out_8442554896767153927[112] = 0;
   out_8442554896767153927[113] = 0;
   out_8442554896767153927[114] = 1;
   out_8442554896767153927[115] = 0;
   out_8442554896767153927[116] = 0;
   out_8442554896767153927[117] = 0;
   out_8442554896767153927[118] = 0;
   out_8442554896767153927[119] = 0;
   out_8442554896767153927[120] = 0;
   out_8442554896767153927[121] = 0;
   out_8442554896767153927[122] = 0;
   out_8442554896767153927[123] = 0;
   out_8442554896767153927[124] = 0;
   out_8442554896767153927[125] = 0;
   out_8442554896767153927[126] = 0;
   out_8442554896767153927[127] = 0;
   out_8442554896767153927[128] = 0;
   out_8442554896767153927[129] = 0;
   out_8442554896767153927[130] = 0;
   out_8442554896767153927[131] = 0;
   out_8442554896767153927[132] = 0;
   out_8442554896767153927[133] = 1;
   out_8442554896767153927[134] = 0;
   out_8442554896767153927[135] = 0;
   out_8442554896767153927[136] = 0;
   out_8442554896767153927[137] = 0;
   out_8442554896767153927[138] = 0;
   out_8442554896767153927[139] = 0;
   out_8442554896767153927[140] = 0;
   out_8442554896767153927[141] = 0;
   out_8442554896767153927[142] = 0;
   out_8442554896767153927[143] = 0;
   out_8442554896767153927[144] = 0;
   out_8442554896767153927[145] = 0;
   out_8442554896767153927[146] = 0;
   out_8442554896767153927[147] = 0;
   out_8442554896767153927[148] = 0;
   out_8442554896767153927[149] = 0;
   out_8442554896767153927[150] = 0;
   out_8442554896767153927[151] = 0;
   out_8442554896767153927[152] = 1;
   out_8442554896767153927[153] = 0;
   out_8442554896767153927[154] = 0;
   out_8442554896767153927[155] = 0;
   out_8442554896767153927[156] = 0;
   out_8442554896767153927[157] = 0;
   out_8442554896767153927[158] = 0;
   out_8442554896767153927[159] = 0;
   out_8442554896767153927[160] = 0;
   out_8442554896767153927[161] = 0;
   out_8442554896767153927[162] = 0;
   out_8442554896767153927[163] = 0;
   out_8442554896767153927[164] = 0;
   out_8442554896767153927[165] = 0;
   out_8442554896767153927[166] = 0;
   out_8442554896767153927[167] = 0;
   out_8442554896767153927[168] = 0;
   out_8442554896767153927[169] = 0;
   out_8442554896767153927[170] = 0;
   out_8442554896767153927[171] = 1;
   out_8442554896767153927[172] = 0;
   out_8442554896767153927[173] = 0;
   out_8442554896767153927[174] = 0;
   out_8442554896767153927[175] = 0;
   out_8442554896767153927[176] = 0;
   out_8442554896767153927[177] = 0;
   out_8442554896767153927[178] = 0;
   out_8442554896767153927[179] = 0;
   out_8442554896767153927[180] = 0;
   out_8442554896767153927[181] = 0;
   out_8442554896767153927[182] = 0;
   out_8442554896767153927[183] = 0;
   out_8442554896767153927[184] = 0;
   out_8442554896767153927[185] = 0;
   out_8442554896767153927[186] = 0;
   out_8442554896767153927[187] = 0;
   out_8442554896767153927[188] = 0;
   out_8442554896767153927[189] = 0;
   out_8442554896767153927[190] = 1;
   out_8442554896767153927[191] = 0;
   out_8442554896767153927[192] = 0;
   out_8442554896767153927[193] = 0;
   out_8442554896767153927[194] = 0;
   out_8442554896767153927[195] = 0;
   out_8442554896767153927[196] = 0;
   out_8442554896767153927[197] = 0;
   out_8442554896767153927[198] = 0;
   out_8442554896767153927[199] = 0;
   out_8442554896767153927[200] = 0;
   out_8442554896767153927[201] = 0;
   out_8442554896767153927[202] = 0;
   out_8442554896767153927[203] = 0;
   out_8442554896767153927[204] = 0;
   out_8442554896767153927[205] = 0;
   out_8442554896767153927[206] = 0;
   out_8442554896767153927[207] = 0;
   out_8442554896767153927[208] = 0;
   out_8442554896767153927[209] = 1;
   out_8442554896767153927[210] = 0;
   out_8442554896767153927[211] = 0;
   out_8442554896767153927[212] = 0;
   out_8442554896767153927[213] = 0;
   out_8442554896767153927[214] = 0;
   out_8442554896767153927[215] = 0;
   out_8442554896767153927[216] = 0;
   out_8442554896767153927[217] = 0;
   out_8442554896767153927[218] = 0;
   out_8442554896767153927[219] = 0;
   out_8442554896767153927[220] = 0;
   out_8442554896767153927[221] = 0;
   out_8442554896767153927[222] = 0;
   out_8442554896767153927[223] = 0;
   out_8442554896767153927[224] = 0;
   out_8442554896767153927[225] = 0;
   out_8442554896767153927[226] = 0;
   out_8442554896767153927[227] = 0;
   out_8442554896767153927[228] = 1;
   out_8442554896767153927[229] = 0;
   out_8442554896767153927[230] = 0;
   out_8442554896767153927[231] = 0;
   out_8442554896767153927[232] = 0;
   out_8442554896767153927[233] = 0;
   out_8442554896767153927[234] = 0;
   out_8442554896767153927[235] = 0;
   out_8442554896767153927[236] = 0;
   out_8442554896767153927[237] = 0;
   out_8442554896767153927[238] = 0;
   out_8442554896767153927[239] = 0;
   out_8442554896767153927[240] = 0;
   out_8442554896767153927[241] = 0;
   out_8442554896767153927[242] = 0;
   out_8442554896767153927[243] = 0;
   out_8442554896767153927[244] = 0;
   out_8442554896767153927[245] = 0;
   out_8442554896767153927[246] = 0;
   out_8442554896767153927[247] = 1;
   out_8442554896767153927[248] = 0;
   out_8442554896767153927[249] = 0;
   out_8442554896767153927[250] = 0;
   out_8442554896767153927[251] = 0;
   out_8442554896767153927[252] = 0;
   out_8442554896767153927[253] = 0;
   out_8442554896767153927[254] = 0;
   out_8442554896767153927[255] = 0;
   out_8442554896767153927[256] = 0;
   out_8442554896767153927[257] = 0;
   out_8442554896767153927[258] = 0;
   out_8442554896767153927[259] = 0;
   out_8442554896767153927[260] = 0;
   out_8442554896767153927[261] = 0;
   out_8442554896767153927[262] = 0;
   out_8442554896767153927[263] = 0;
   out_8442554896767153927[264] = 0;
   out_8442554896767153927[265] = 0;
   out_8442554896767153927[266] = 1;
   out_8442554896767153927[267] = 0;
   out_8442554896767153927[268] = 0;
   out_8442554896767153927[269] = 0;
   out_8442554896767153927[270] = 0;
   out_8442554896767153927[271] = 0;
   out_8442554896767153927[272] = 0;
   out_8442554896767153927[273] = 0;
   out_8442554896767153927[274] = 0;
   out_8442554896767153927[275] = 0;
   out_8442554896767153927[276] = 0;
   out_8442554896767153927[277] = 0;
   out_8442554896767153927[278] = 0;
   out_8442554896767153927[279] = 0;
   out_8442554896767153927[280] = 0;
   out_8442554896767153927[281] = 0;
   out_8442554896767153927[282] = 0;
   out_8442554896767153927[283] = 0;
   out_8442554896767153927[284] = 0;
   out_8442554896767153927[285] = 1;
   out_8442554896767153927[286] = 0;
   out_8442554896767153927[287] = 0;
   out_8442554896767153927[288] = 0;
   out_8442554896767153927[289] = 0;
   out_8442554896767153927[290] = 0;
   out_8442554896767153927[291] = 0;
   out_8442554896767153927[292] = 0;
   out_8442554896767153927[293] = 0;
   out_8442554896767153927[294] = 0;
   out_8442554896767153927[295] = 0;
   out_8442554896767153927[296] = 0;
   out_8442554896767153927[297] = 0;
   out_8442554896767153927[298] = 0;
   out_8442554896767153927[299] = 0;
   out_8442554896767153927[300] = 0;
   out_8442554896767153927[301] = 0;
   out_8442554896767153927[302] = 0;
   out_8442554896767153927[303] = 0;
   out_8442554896767153927[304] = 1;
   out_8442554896767153927[305] = 0;
   out_8442554896767153927[306] = 0;
   out_8442554896767153927[307] = 0;
   out_8442554896767153927[308] = 0;
   out_8442554896767153927[309] = 0;
   out_8442554896767153927[310] = 0;
   out_8442554896767153927[311] = 0;
   out_8442554896767153927[312] = 0;
   out_8442554896767153927[313] = 0;
   out_8442554896767153927[314] = 0;
   out_8442554896767153927[315] = 0;
   out_8442554896767153927[316] = 0;
   out_8442554896767153927[317] = 0;
   out_8442554896767153927[318] = 0;
   out_8442554896767153927[319] = 0;
   out_8442554896767153927[320] = 0;
   out_8442554896767153927[321] = 0;
   out_8442554896767153927[322] = 0;
   out_8442554896767153927[323] = 1;
}
void h_4(double *state, double *unused, double *out_4620273651401178320) {
   out_4620273651401178320[0] = state[6] + state[9];
   out_4620273651401178320[1] = state[7] + state[10];
   out_4620273651401178320[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_1920418479440207386) {
   out_1920418479440207386[0] = 0;
   out_1920418479440207386[1] = 0;
   out_1920418479440207386[2] = 0;
   out_1920418479440207386[3] = 0;
   out_1920418479440207386[4] = 0;
   out_1920418479440207386[5] = 0;
   out_1920418479440207386[6] = 1;
   out_1920418479440207386[7] = 0;
   out_1920418479440207386[8] = 0;
   out_1920418479440207386[9] = 1;
   out_1920418479440207386[10] = 0;
   out_1920418479440207386[11] = 0;
   out_1920418479440207386[12] = 0;
   out_1920418479440207386[13] = 0;
   out_1920418479440207386[14] = 0;
   out_1920418479440207386[15] = 0;
   out_1920418479440207386[16] = 0;
   out_1920418479440207386[17] = 0;
   out_1920418479440207386[18] = 0;
   out_1920418479440207386[19] = 0;
   out_1920418479440207386[20] = 0;
   out_1920418479440207386[21] = 0;
   out_1920418479440207386[22] = 0;
   out_1920418479440207386[23] = 0;
   out_1920418479440207386[24] = 0;
   out_1920418479440207386[25] = 1;
   out_1920418479440207386[26] = 0;
   out_1920418479440207386[27] = 0;
   out_1920418479440207386[28] = 1;
   out_1920418479440207386[29] = 0;
   out_1920418479440207386[30] = 0;
   out_1920418479440207386[31] = 0;
   out_1920418479440207386[32] = 0;
   out_1920418479440207386[33] = 0;
   out_1920418479440207386[34] = 0;
   out_1920418479440207386[35] = 0;
   out_1920418479440207386[36] = 0;
   out_1920418479440207386[37] = 0;
   out_1920418479440207386[38] = 0;
   out_1920418479440207386[39] = 0;
   out_1920418479440207386[40] = 0;
   out_1920418479440207386[41] = 0;
   out_1920418479440207386[42] = 0;
   out_1920418479440207386[43] = 0;
   out_1920418479440207386[44] = 1;
   out_1920418479440207386[45] = 0;
   out_1920418479440207386[46] = 0;
   out_1920418479440207386[47] = 1;
   out_1920418479440207386[48] = 0;
   out_1920418479440207386[49] = 0;
   out_1920418479440207386[50] = 0;
   out_1920418479440207386[51] = 0;
   out_1920418479440207386[52] = 0;
   out_1920418479440207386[53] = 0;
}
void h_10(double *state, double *unused, double *out_5195646911226669932) {
   out_5195646911226669932[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_5195646911226669932[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_5195646911226669932[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_3018951469707086557) {
   out_3018951469707086557[0] = 0;
   out_3018951469707086557[1] = 9.8100000000000005*cos(state[1]);
   out_3018951469707086557[2] = 0;
   out_3018951469707086557[3] = 0;
   out_3018951469707086557[4] = -state[8];
   out_3018951469707086557[5] = state[7];
   out_3018951469707086557[6] = 0;
   out_3018951469707086557[7] = state[5];
   out_3018951469707086557[8] = -state[4];
   out_3018951469707086557[9] = 0;
   out_3018951469707086557[10] = 0;
   out_3018951469707086557[11] = 0;
   out_3018951469707086557[12] = 1;
   out_3018951469707086557[13] = 0;
   out_3018951469707086557[14] = 0;
   out_3018951469707086557[15] = 1;
   out_3018951469707086557[16] = 0;
   out_3018951469707086557[17] = 0;
   out_3018951469707086557[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_3018951469707086557[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_3018951469707086557[20] = 0;
   out_3018951469707086557[21] = state[8];
   out_3018951469707086557[22] = 0;
   out_3018951469707086557[23] = -state[6];
   out_3018951469707086557[24] = -state[5];
   out_3018951469707086557[25] = 0;
   out_3018951469707086557[26] = state[3];
   out_3018951469707086557[27] = 0;
   out_3018951469707086557[28] = 0;
   out_3018951469707086557[29] = 0;
   out_3018951469707086557[30] = 0;
   out_3018951469707086557[31] = 1;
   out_3018951469707086557[32] = 0;
   out_3018951469707086557[33] = 0;
   out_3018951469707086557[34] = 1;
   out_3018951469707086557[35] = 0;
   out_3018951469707086557[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_3018951469707086557[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_3018951469707086557[38] = 0;
   out_3018951469707086557[39] = -state[7];
   out_3018951469707086557[40] = state[6];
   out_3018951469707086557[41] = 0;
   out_3018951469707086557[42] = state[4];
   out_3018951469707086557[43] = -state[3];
   out_3018951469707086557[44] = 0;
   out_3018951469707086557[45] = 0;
   out_3018951469707086557[46] = 0;
   out_3018951469707086557[47] = 0;
   out_3018951469707086557[48] = 0;
   out_3018951469707086557[49] = 0;
   out_3018951469707086557[50] = 1;
   out_3018951469707086557[51] = 0;
   out_3018951469707086557[52] = 0;
   out_3018951469707086557[53] = 1;
}
void h_13(double *state, double *unused, double *out_6751569900790128468) {
   out_6751569900790128468[0] = state[3];
   out_6751569900790128468[1] = state[4];
   out_6751569900790128468[2] = state[5];
}
void H_13(double *state, double *unused, double *out_1355816559758363282) {
   out_1355816559758363282[0] = 0;
   out_1355816559758363282[1] = 0;
   out_1355816559758363282[2] = 0;
   out_1355816559758363282[3] = 1;
   out_1355816559758363282[4] = 0;
   out_1355816559758363282[5] = 0;
   out_1355816559758363282[6] = 0;
   out_1355816559758363282[7] = 0;
   out_1355816559758363282[8] = 0;
   out_1355816559758363282[9] = 0;
   out_1355816559758363282[10] = 0;
   out_1355816559758363282[11] = 0;
   out_1355816559758363282[12] = 0;
   out_1355816559758363282[13] = 0;
   out_1355816559758363282[14] = 0;
   out_1355816559758363282[15] = 0;
   out_1355816559758363282[16] = 0;
   out_1355816559758363282[17] = 0;
   out_1355816559758363282[18] = 0;
   out_1355816559758363282[19] = 0;
   out_1355816559758363282[20] = 0;
   out_1355816559758363282[21] = 0;
   out_1355816559758363282[22] = 1;
   out_1355816559758363282[23] = 0;
   out_1355816559758363282[24] = 0;
   out_1355816559758363282[25] = 0;
   out_1355816559758363282[26] = 0;
   out_1355816559758363282[27] = 0;
   out_1355816559758363282[28] = 0;
   out_1355816559758363282[29] = 0;
   out_1355816559758363282[30] = 0;
   out_1355816559758363282[31] = 0;
   out_1355816559758363282[32] = 0;
   out_1355816559758363282[33] = 0;
   out_1355816559758363282[34] = 0;
   out_1355816559758363282[35] = 0;
   out_1355816559758363282[36] = 0;
   out_1355816559758363282[37] = 0;
   out_1355816559758363282[38] = 0;
   out_1355816559758363282[39] = 0;
   out_1355816559758363282[40] = 0;
   out_1355816559758363282[41] = 1;
   out_1355816559758363282[42] = 0;
   out_1355816559758363282[43] = 0;
   out_1355816559758363282[44] = 0;
   out_1355816559758363282[45] = 0;
   out_1355816559758363282[46] = 0;
   out_1355816559758363282[47] = 0;
   out_1355816559758363282[48] = 0;
   out_1355816559758363282[49] = 0;
   out_1355816559758363282[50] = 0;
   out_1355816559758363282[51] = 0;
   out_1355816559758363282[52] = 0;
   out_1355816559758363282[53] = 0;
}
void h_14(double *state, double *unused, double *out_7170009751961281046) {
   out_7170009751961281046[0] = state[6];
   out_7170009751961281046[1] = state[7];
   out_7170009751961281046[2] = state[8];
}
void H_14(double *state, double *unused, double *out_5003206911735579682) {
   out_5003206911735579682[0] = 0;
   out_5003206911735579682[1] = 0;
   out_5003206911735579682[2] = 0;
   out_5003206911735579682[3] = 0;
   out_5003206911735579682[4] = 0;
   out_5003206911735579682[5] = 0;
   out_5003206911735579682[6] = 1;
   out_5003206911735579682[7] = 0;
   out_5003206911735579682[8] = 0;
   out_5003206911735579682[9] = 0;
   out_5003206911735579682[10] = 0;
   out_5003206911735579682[11] = 0;
   out_5003206911735579682[12] = 0;
   out_5003206911735579682[13] = 0;
   out_5003206911735579682[14] = 0;
   out_5003206911735579682[15] = 0;
   out_5003206911735579682[16] = 0;
   out_5003206911735579682[17] = 0;
   out_5003206911735579682[18] = 0;
   out_5003206911735579682[19] = 0;
   out_5003206911735579682[20] = 0;
   out_5003206911735579682[21] = 0;
   out_5003206911735579682[22] = 0;
   out_5003206911735579682[23] = 0;
   out_5003206911735579682[24] = 0;
   out_5003206911735579682[25] = 1;
   out_5003206911735579682[26] = 0;
   out_5003206911735579682[27] = 0;
   out_5003206911735579682[28] = 0;
   out_5003206911735579682[29] = 0;
   out_5003206911735579682[30] = 0;
   out_5003206911735579682[31] = 0;
   out_5003206911735579682[32] = 0;
   out_5003206911735579682[33] = 0;
   out_5003206911735579682[34] = 0;
   out_5003206911735579682[35] = 0;
   out_5003206911735579682[36] = 0;
   out_5003206911735579682[37] = 0;
   out_5003206911735579682[38] = 0;
   out_5003206911735579682[39] = 0;
   out_5003206911735579682[40] = 0;
   out_5003206911735579682[41] = 0;
   out_5003206911735579682[42] = 0;
   out_5003206911735579682[43] = 0;
   out_5003206911735579682[44] = 1;
   out_5003206911735579682[45] = 0;
   out_5003206911735579682[46] = 0;
   out_5003206911735579682[47] = 0;
   out_5003206911735579682[48] = 0;
   out_5003206911735579682[49] = 0;
   out_5003206911735579682[50] = 0;
   out_5003206911735579682[51] = 0;
   out_5003206911735579682[52] = 0;
   out_5003206911735579682[53] = 0;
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
void pose_err_fun(double *nom_x, double *delta_x, double *out_1930916094206653474) {
  err_fun(nom_x, delta_x, out_1930916094206653474);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_4239099405017023164) {
  inv_err_fun(nom_x, true_x, out_4239099405017023164);
}
void pose_H_mod_fun(double *state, double *out_2674579481494919993) {
  H_mod_fun(state, out_2674579481494919993);
}
void pose_f_fun(double *state, double dt, double *out_4531956068230545920) {
  f_fun(state,  dt, out_4531956068230545920);
}
void pose_F_fun(double *state, double dt, double *out_8442554896767153927) {
  F_fun(state,  dt, out_8442554896767153927);
}
void pose_h_4(double *state, double *unused, double *out_4620273651401178320) {
  h_4(state, unused, out_4620273651401178320);
}
void pose_H_4(double *state, double *unused, double *out_1920418479440207386) {
  H_4(state, unused, out_1920418479440207386);
}
void pose_h_10(double *state, double *unused, double *out_5195646911226669932) {
  h_10(state, unused, out_5195646911226669932);
}
void pose_H_10(double *state, double *unused, double *out_3018951469707086557) {
  H_10(state, unused, out_3018951469707086557);
}
void pose_h_13(double *state, double *unused, double *out_6751569900790128468) {
  h_13(state, unused, out_6751569900790128468);
}
void pose_H_13(double *state, double *unused, double *out_1355816559758363282) {
  H_13(state, unused, out_1355816559758363282);
}
void pose_h_14(double *state, double *unused, double *out_7170009751961281046) {
  h_14(state, unused, out_7170009751961281046);
}
void pose_H_14(double *state, double *unused, double *out_5003206911735579682) {
  H_14(state, unused, out_5003206911735579682);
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
