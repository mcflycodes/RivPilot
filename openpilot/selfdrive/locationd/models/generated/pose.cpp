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
void err_fun(double *nom_x, double *delta_x, double *out_5570424995159241213) {
   out_5570424995159241213[0] = delta_x[0] + nom_x[0];
   out_5570424995159241213[1] = delta_x[1] + nom_x[1];
   out_5570424995159241213[2] = delta_x[2] + nom_x[2];
   out_5570424995159241213[3] = delta_x[3] + nom_x[3];
   out_5570424995159241213[4] = delta_x[4] + nom_x[4];
   out_5570424995159241213[5] = delta_x[5] + nom_x[5];
   out_5570424995159241213[6] = delta_x[6] + nom_x[6];
   out_5570424995159241213[7] = delta_x[7] + nom_x[7];
   out_5570424995159241213[8] = delta_x[8] + nom_x[8];
   out_5570424995159241213[9] = delta_x[9] + nom_x[9];
   out_5570424995159241213[10] = delta_x[10] + nom_x[10];
   out_5570424995159241213[11] = delta_x[11] + nom_x[11];
   out_5570424995159241213[12] = delta_x[12] + nom_x[12];
   out_5570424995159241213[13] = delta_x[13] + nom_x[13];
   out_5570424995159241213[14] = delta_x[14] + nom_x[14];
   out_5570424995159241213[15] = delta_x[15] + nom_x[15];
   out_5570424995159241213[16] = delta_x[16] + nom_x[16];
   out_5570424995159241213[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_4177606764192039687) {
   out_4177606764192039687[0] = -nom_x[0] + true_x[0];
   out_4177606764192039687[1] = -nom_x[1] + true_x[1];
   out_4177606764192039687[2] = -nom_x[2] + true_x[2];
   out_4177606764192039687[3] = -nom_x[3] + true_x[3];
   out_4177606764192039687[4] = -nom_x[4] + true_x[4];
   out_4177606764192039687[5] = -nom_x[5] + true_x[5];
   out_4177606764192039687[6] = -nom_x[6] + true_x[6];
   out_4177606764192039687[7] = -nom_x[7] + true_x[7];
   out_4177606764192039687[8] = -nom_x[8] + true_x[8];
   out_4177606764192039687[9] = -nom_x[9] + true_x[9];
   out_4177606764192039687[10] = -nom_x[10] + true_x[10];
   out_4177606764192039687[11] = -nom_x[11] + true_x[11];
   out_4177606764192039687[12] = -nom_x[12] + true_x[12];
   out_4177606764192039687[13] = -nom_x[13] + true_x[13];
   out_4177606764192039687[14] = -nom_x[14] + true_x[14];
   out_4177606764192039687[15] = -nom_x[15] + true_x[15];
   out_4177606764192039687[16] = -nom_x[16] + true_x[16];
   out_4177606764192039687[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_5994720664739020871) {
   out_5994720664739020871[0] = 1.0;
   out_5994720664739020871[1] = 0.0;
   out_5994720664739020871[2] = 0.0;
   out_5994720664739020871[3] = 0.0;
   out_5994720664739020871[4] = 0.0;
   out_5994720664739020871[5] = 0.0;
   out_5994720664739020871[6] = 0.0;
   out_5994720664739020871[7] = 0.0;
   out_5994720664739020871[8] = 0.0;
   out_5994720664739020871[9] = 0.0;
   out_5994720664739020871[10] = 0.0;
   out_5994720664739020871[11] = 0.0;
   out_5994720664739020871[12] = 0.0;
   out_5994720664739020871[13] = 0.0;
   out_5994720664739020871[14] = 0.0;
   out_5994720664739020871[15] = 0.0;
   out_5994720664739020871[16] = 0.0;
   out_5994720664739020871[17] = 0.0;
   out_5994720664739020871[18] = 0.0;
   out_5994720664739020871[19] = 1.0;
   out_5994720664739020871[20] = 0.0;
   out_5994720664739020871[21] = 0.0;
   out_5994720664739020871[22] = 0.0;
   out_5994720664739020871[23] = 0.0;
   out_5994720664739020871[24] = 0.0;
   out_5994720664739020871[25] = 0.0;
   out_5994720664739020871[26] = 0.0;
   out_5994720664739020871[27] = 0.0;
   out_5994720664739020871[28] = 0.0;
   out_5994720664739020871[29] = 0.0;
   out_5994720664739020871[30] = 0.0;
   out_5994720664739020871[31] = 0.0;
   out_5994720664739020871[32] = 0.0;
   out_5994720664739020871[33] = 0.0;
   out_5994720664739020871[34] = 0.0;
   out_5994720664739020871[35] = 0.0;
   out_5994720664739020871[36] = 0.0;
   out_5994720664739020871[37] = 0.0;
   out_5994720664739020871[38] = 1.0;
   out_5994720664739020871[39] = 0.0;
   out_5994720664739020871[40] = 0.0;
   out_5994720664739020871[41] = 0.0;
   out_5994720664739020871[42] = 0.0;
   out_5994720664739020871[43] = 0.0;
   out_5994720664739020871[44] = 0.0;
   out_5994720664739020871[45] = 0.0;
   out_5994720664739020871[46] = 0.0;
   out_5994720664739020871[47] = 0.0;
   out_5994720664739020871[48] = 0.0;
   out_5994720664739020871[49] = 0.0;
   out_5994720664739020871[50] = 0.0;
   out_5994720664739020871[51] = 0.0;
   out_5994720664739020871[52] = 0.0;
   out_5994720664739020871[53] = 0.0;
   out_5994720664739020871[54] = 0.0;
   out_5994720664739020871[55] = 0.0;
   out_5994720664739020871[56] = 0.0;
   out_5994720664739020871[57] = 1.0;
   out_5994720664739020871[58] = 0.0;
   out_5994720664739020871[59] = 0.0;
   out_5994720664739020871[60] = 0.0;
   out_5994720664739020871[61] = 0.0;
   out_5994720664739020871[62] = 0.0;
   out_5994720664739020871[63] = 0.0;
   out_5994720664739020871[64] = 0.0;
   out_5994720664739020871[65] = 0.0;
   out_5994720664739020871[66] = 0.0;
   out_5994720664739020871[67] = 0.0;
   out_5994720664739020871[68] = 0.0;
   out_5994720664739020871[69] = 0.0;
   out_5994720664739020871[70] = 0.0;
   out_5994720664739020871[71] = 0.0;
   out_5994720664739020871[72] = 0.0;
   out_5994720664739020871[73] = 0.0;
   out_5994720664739020871[74] = 0.0;
   out_5994720664739020871[75] = 0.0;
   out_5994720664739020871[76] = 1.0;
   out_5994720664739020871[77] = 0.0;
   out_5994720664739020871[78] = 0.0;
   out_5994720664739020871[79] = 0.0;
   out_5994720664739020871[80] = 0.0;
   out_5994720664739020871[81] = 0.0;
   out_5994720664739020871[82] = 0.0;
   out_5994720664739020871[83] = 0.0;
   out_5994720664739020871[84] = 0.0;
   out_5994720664739020871[85] = 0.0;
   out_5994720664739020871[86] = 0.0;
   out_5994720664739020871[87] = 0.0;
   out_5994720664739020871[88] = 0.0;
   out_5994720664739020871[89] = 0.0;
   out_5994720664739020871[90] = 0.0;
   out_5994720664739020871[91] = 0.0;
   out_5994720664739020871[92] = 0.0;
   out_5994720664739020871[93] = 0.0;
   out_5994720664739020871[94] = 0.0;
   out_5994720664739020871[95] = 1.0;
   out_5994720664739020871[96] = 0.0;
   out_5994720664739020871[97] = 0.0;
   out_5994720664739020871[98] = 0.0;
   out_5994720664739020871[99] = 0.0;
   out_5994720664739020871[100] = 0.0;
   out_5994720664739020871[101] = 0.0;
   out_5994720664739020871[102] = 0.0;
   out_5994720664739020871[103] = 0.0;
   out_5994720664739020871[104] = 0.0;
   out_5994720664739020871[105] = 0.0;
   out_5994720664739020871[106] = 0.0;
   out_5994720664739020871[107] = 0.0;
   out_5994720664739020871[108] = 0.0;
   out_5994720664739020871[109] = 0.0;
   out_5994720664739020871[110] = 0.0;
   out_5994720664739020871[111] = 0.0;
   out_5994720664739020871[112] = 0.0;
   out_5994720664739020871[113] = 0.0;
   out_5994720664739020871[114] = 1.0;
   out_5994720664739020871[115] = 0.0;
   out_5994720664739020871[116] = 0.0;
   out_5994720664739020871[117] = 0.0;
   out_5994720664739020871[118] = 0.0;
   out_5994720664739020871[119] = 0.0;
   out_5994720664739020871[120] = 0.0;
   out_5994720664739020871[121] = 0.0;
   out_5994720664739020871[122] = 0.0;
   out_5994720664739020871[123] = 0.0;
   out_5994720664739020871[124] = 0.0;
   out_5994720664739020871[125] = 0.0;
   out_5994720664739020871[126] = 0.0;
   out_5994720664739020871[127] = 0.0;
   out_5994720664739020871[128] = 0.0;
   out_5994720664739020871[129] = 0.0;
   out_5994720664739020871[130] = 0.0;
   out_5994720664739020871[131] = 0.0;
   out_5994720664739020871[132] = 0.0;
   out_5994720664739020871[133] = 1.0;
   out_5994720664739020871[134] = 0.0;
   out_5994720664739020871[135] = 0.0;
   out_5994720664739020871[136] = 0.0;
   out_5994720664739020871[137] = 0.0;
   out_5994720664739020871[138] = 0.0;
   out_5994720664739020871[139] = 0.0;
   out_5994720664739020871[140] = 0.0;
   out_5994720664739020871[141] = 0.0;
   out_5994720664739020871[142] = 0.0;
   out_5994720664739020871[143] = 0.0;
   out_5994720664739020871[144] = 0.0;
   out_5994720664739020871[145] = 0.0;
   out_5994720664739020871[146] = 0.0;
   out_5994720664739020871[147] = 0.0;
   out_5994720664739020871[148] = 0.0;
   out_5994720664739020871[149] = 0.0;
   out_5994720664739020871[150] = 0.0;
   out_5994720664739020871[151] = 0.0;
   out_5994720664739020871[152] = 1.0;
   out_5994720664739020871[153] = 0.0;
   out_5994720664739020871[154] = 0.0;
   out_5994720664739020871[155] = 0.0;
   out_5994720664739020871[156] = 0.0;
   out_5994720664739020871[157] = 0.0;
   out_5994720664739020871[158] = 0.0;
   out_5994720664739020871[159] = 0.0;
   out_5994720664739020871[160] = 0.0;
   out_5994720664739020871[161] = 0.0;
   out_5994720664739020871[162] = 0.0;
   out_5994720664739020871[163] = 0.0;
   out_5994720664739020871[164] = 0.0;
   out_5994720664739020871[165] = 0.0;
   out_5994720664739020871[166] = 0.0;
   out_5994720664739020871[167] = 0.0;
   out_5994720664739020871[168] = 0.0;
   out_5994720664739020871[169] = 0.0;
   out_5994720664739020871[170] = 0.0;
   out_5994720664739020871[171] = 1.0;
   out_5994720664739020871[172] = 0.0;
   out_5994720664739020871[173] = 0.0;
   out_5994720664739020871[174] = 0.0;
   out_5994720664739020871[175] = 0.0;
   out_5994720664739020871[176] = 0.0;
   out_5994720664739020871[177] = 0.0;
   out_5994720664739020871[178] = 0.0;
   out_5994720664739020871[179] = 0.0;
   out_5994720664739020871[180] = 0.0;
   out_5994720664739020871[181] = 0.0;
   out_5994720664739020871[182] = 0.0;
   out_5994720664739020871[183] = 0.0;
   out_5994720664739020871[184] = 0.0;
   out_5994720664739020871[185] = 0.0;
   out_5994720664739020871[186] = 0.0;
   out_5994720664739020871[187] = 0.0;
   out_5994720664739020871[188] = 0.0;
   out_5994720664739020871[189] = 0.0;
   out_5994720664739020871[190] = 1.0;
   out_5994720664739020871[191] = 0.0;
   out_5994720664739020871[192] = 0.0;
   out_5994720664739020871[193] = 0.0;
   out_5994720664739020871[194] = 0.0;
   out_5994720664739020871[195] = 0.0;
   out_5994720664739020871[196] = 0.0;
   out_5994720664739020871[197] = 0.0;
   out_5994720664739020871[198] = 0.0;
   out_5994720664739020871[199] = 0.0;
   out_5994720664739020871[200] = 0.0;
   out_5994720664739020871[201] = 0.0;
   out_5994720664739020871[202] = 0.0;
   out_5994720664739020871[203] = 0.0;
   out_5994720664739020871[204] = 0.0;
   out_5994720664739020871[205] = 0.0;
   out_5994720664739020871[206] = 0.0;
   out_5994720664739020871[207] = 0.0;
   out_5994720664739020871[208] = 0.0;
   out_5994720664739020871[209] = 1.0;
   out_5994720664739020871[210] = 0.0;
   out_5994720664739020871[211] = 0.0;
   out_5994720664739020871[212] = 0.0;
   out_5994720664739020871[213] = 0.0;
   out_5994720664739020871[214] = 0.0;
   out_5994720664739020871[215] = 0.0;
   out_5994720664739020871[216] = 0.0;
   out_5994720664739020871[217] = 0.0;
   out_5994720664739020871[218] = 0.0;
   out_5994720664739020871[219] = 0.0;
   out_5994720664739020871[220] = 0.0;
   out_5994720664739020871[221] = 0.0;
   out_5994720664739020871[222] = 0.0;
   out_5994720664739020871[223] = 0.0;
   out_5994720664739020871[224] = 0.0;
   out_5994720664739020871[225] = 0.0;
   out_5994720664739020871[226] = 0.0;
   out_5994720664739020871[227] = 0.0;
   out_5994720664739020871[228] = 1.0;
   out_5994720664739020871[229] = 0.0;
   out_5994720664739020871[230] = 0.0;
   out_5994720664739020871[231] = 0.0;
   out_5994720664739020871[232] = 0.0;
   out_5994720664739020871[233] = 0.0;
   out_5994720664739020871[234] = 0.0;
   out_5994720664739020871[235] = 0.0;
   out_5994720664739020871[236] = 0.0;
   out_5994720664739020871[237] = 0.0;
   out_5994720664739020871[238] = 0.0;
   out_5994720664739020871[239] = 0.0;
   out_5994720664739020871[240] = 0.0;
   out_5994720664739020871[241] = 0.0;
   out_5994720664739020871[242] = 0.0;
   out_5994720664739020871[243] = 0.0;
   out_5994720664739020871[244] = 0.0;
   out_5994720664739020871[245] = 0.0;
   out_5994720664739020871[246] = 0.0;
   out_5994720664739020871[247] = 1.0;
   out_5994720664739020871[248] = 0.0;
   out_5994720664739020871[249] = 0.0;
   out_5994720664739020871[250] = 0.0;
   out_5994720664739020871[251] = 0.0;
   out_5994720664739020871[252] = 0.0;
   out_5994720664739020871[253] = 0.0;
   out_5994720664739020871[254] = 0.0;
   out_5994720664739020871[255] = 0.0;
   out_5994720664739020871[256] = 0.0;
   out_5994720664739020871[257] = 0.0;
   out_5994720664739020871[258] = 0.0;
   out_5994720664739020871[259] = 0.0;
   out_5994720664739020871[260] = 0.0;
   out_5994720664739020871[261] = 0.0;
   out_5994720664739020871[262] = 0.0;
   out_5994720664739020871[263] = 0.0;
   out_5994720664739020871[264] = 0.0;
   out_5994720664739020871[265] = 0.0;
   out_5994720664739020871[266] = 1.0;
   out_5994720664739020871[267] = 0.0;
   out_5994720664739020871[268] = 0.0;
   out_5994720664739020871[269] = 0.0;
   out_5994720664739020871[270] = 0.0;
   out_5994720664739020871[271] = 0.0;
   out_5994720664739020871[272] = 0.0;
   out_5994720664739020871[273] = 0.0;
   out_5994720664739020871[274] = 0.0;
   out_5994720664739020871[275] = 0.0;
   out_5994720664739020871[276] = 0.0;
   out_5994720664739020871[277] = 0.0;
   out_5994720664739020871[278] = 0.0;
   out_5994720664739020871[279] = 0.0;
   out_5994720664739020871[280] = 0.0;
   out_5994720664739020871[281] = 0.0;
   out_5994720664739020871[282] = 0.0;
   out_5994720664739020871[283] = 0.0;
   out_5994720664739020871[284] = 0.0;
   out_5994720664739020871[285] = 1.0;
   out_5994720664739020871[286] = 0.0;
   out_5994720664739020871[287] = 0.0;
   out_5994720664739020871[288] = 0.0;
   out_5994720664739020871[289] = 0.0;
   out_5994720664739020871[290] = 0.0;
   out_5994720664739020871[291] = 0.0;
   out_5994720664739020871[292] = 0.0;
   out_5994720664739020871[293] = 0.0;
   out_5994720664739020871[294] = 0.0;
   out_5994720664739020871[295] = 0.0;
   out_5994720664739020871[296] = 0.0;
   out_5994720664739020871[297] = 0.0;
   out_5994720664739020871[298] = 0.0;
   out_5994720664739020871[299] = 0.0;
   out_5994720664739020871[300] = 0.0;
   out_5994720664739020871[301] = 0.0;
   out_5994720664739020871[302] = 0.0;
   out_5994720664739020871[303] = 0.0;
   out_5994720664739020871[304] = 1.0;
   out_5994720664739020871[305] = 0.0;
   out_5994720664739020871[306] = 0.0;
   out_5994720664739020871[307] = 0.0;
   out_5994720664739020871[308] = 0.0;
   out_5994720664739020871[309] = 0.0;
   out_5994720664739020871[310] = 0.0;
   out_5994720664739020871[311] = 0.0;
   out_5994720664739020871[312] = 0.0;
   out_5994720664739020871[313] = 0.0;
   out_5994720664739020871[314] = 0.0;
   out_5994720664739020871[315] = 0.0;
   out_5994720664739020871[316] = 0.0;
   out_5994720664739020871[317] = 0.0;
   out_5994720664739020871[318] = 0.0;
   out_5994720664739020871[319] = 0.0;
   out_5994720664739020871[320] = 0.0;
   out_5994720664739020871[321] = 0.0;
   out_5994720664739020871[322] = 0.0;
   out_5994720664739020871[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_1369284966286519620) {
   out_1369284966286519620[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_1369284966286519620[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_1369284966286519620[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_1369284966286519620[3] = dt*state[12] + state[3];
   out_1369284966286519620[4] = dt*state[13] + state[4];
   out_1369284966286519620[5] = dt*state[14] + state[5];
   out_1369284966286519620[6] = state[6];
   out_1369284966286519620[7] = state[7];
   out_1369284966286519620[8] = state[8];
   out_1369284966286519620[9] = state[9];
   out_1369284966286519620[10] = state[10];
   out_1369284966286519620[11] = state[11];
   out_1369284966286519620[12] = state[12];
   out_1369284966286519620[13] = state[13];
   out_1369284966286519620[14] = state[14];
   out_1369284966286519620[15] = state[15];
   out_1369284966286519620[16] = state[16];
   out_1369284966286519620[17] = state[17];
}
void F_fun(double *state, double dt, double *out_5054665295847829778) {
   out_5054665295847829778[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_5054665295847829778[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_5054665295847829778[2] = 0;
   out_5054665295847829778[3] = 0;
   out_5054665295847829778[4] = 0;
   out_5054665295847829778[5] = 0;
   out_5054665295847829778[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_5054665295847829778[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_5054665295847829778[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_5054665295847829778[9] = 0;
   out_5054665295847829778[10] = 0;
   out_5054665295847829778[11] = 0;
   out_5054665295847829778[12] = 0;
   out_5054665295847829778[13] = 0;
   out_5054665295847829778[14] = 0;
   out_5054665295847829778[15] = 0;
   out_5054665295847829778[16] = 0;
   out_5054665295847829778[17] = 0;
   out_5054665295847829778[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_5054665295847829778[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_5054665295847829778[20] = 0;
   out_5054665295847829778[21] = 0;
   out_5054665295847829778[22] = 0;
   out_5054665295847829778[23] = 0;
   out_5054665295847829778[24] = 0;
   out_5054665295847829778[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_5054665295847829778[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_5054665295847829778[27] = 0;
   out_5054665295847829778[28] = 0;
   out_5054665295847829778[29] = 0;
   out_5054665295847829778[30] = 0;
   out_5054665295847829778[31] = 0;
   out_5054665295847829778[32] = 0;
   out_5054665295847829778[33] = 0;
   out_5054665295847829778[34] = 0;
   out_5054665295847829778[35] = 0;
   out_5054665295847829778[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_5054665295847829778[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_5054665295847829778[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_5054665295847829778[39] = 0;
   out_5054665295847829778[40] = 0;
   out_5054665295847829778[41] = 0;
   out_5054665295847829778[42] = 0;
   out_5054665295847829778[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_5054665295847829778[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_5054665295847829778[45] = 0;
   out_5054665295847829778[46] = 0;
   out_5054665295847829778[47] = 0;
   out_5054665295847829778[48] = 0;
   out_5054665295847829778[49] = 0;
   out_5054665295847829778[50] = 0;
   out_5054665295847829778[51] = 0;
   out_5054665295847829778[52] = 0;
   out_5054665295847829778[53] = 0;
   out_5054665295847829778[54] = 0;
   out_5054665295847829778[55] = 0;
   out_5054665295847829778[56] = 0;
   out_5054665295847829778[57] = 1;
   out_5054665295847829778[58] = 0;
   out_5054665295847829778[59] = 0;
   out_5054665295847829778[60] = 0;
   out_5054665295847829778[61] = 0;
   out_5054665295847829778[62] = 0;
   out_5054665295847829778[63] = 0;
   out_5054665295847829778[64] = 0;
   out_5054665295847829778[65] = 0;
   out_5054665295847829778[66] = dt;
   out_5054665295847829778[67] = 0;
   out_5054665295847829778[68] = 0;
   out_5054665295847829778[69] = 0;
   out_5054665295847829778[70] = 0;
   out_5054665295847829778[71] = 0;
   out_5054665295847829778[72] = 0;
   out_5054665295847829778[73] = 0;
   out_5054665295847829778[74] = 0;
   out_5054665295847829778[75] = 0;
   out_5054665295847829778[76] = 1;
   out_5054665295847829778[77] = 0;
   out_5054665295847829778[78] = 0;
   out_5054665295847829778[79] = 0;
   out_5054665295847829778[80] = 0;
   out_5054665295847829778[81] = 0;
   out_5054665295847829778[82] = 0;
   out_5054665295847829778[83] = 0;
   out_5054665295847829778[84] = 0;
   out_5054665295847829778[85] = dt;
   out_5054665295847829778[86] = 0;
   out_5054665295847829778[87] = 0;
   out_5054665295847829778[88] = 0;
   out_5054665295847829778[89] = 0;
   out_5054665295847829778[90] = 0;
   out_5054665295847829778[91] = 0;
   out_5054665295847829778[92] = 0;
   out_5054665295847829778[93] = 0;
   out_5054665295847829778[94] = 0;
   out_5054665295847829778[95] = 1;
   out_5054665295847829778[96] = 0;
   out_5054665295847829778[97] = 0;
   out_5054665295847829778[98] = 0;
   out_5054665295847829778[99] = 0;
   out_5054665295847829778[100] = 0;
   out_5054665295847829778[101] = 0;
   out_5054665295847829778[102] = 0;
   out_5054665295847829778[103] = 0;
   out_5054665295847829778[104] = dt;
   out_5054665295847829778[105] = 0;
   out_5054665295847829778[106] = 0;
   out_5054665295847829778[107] = 0;
   out_5054665295847829778[108] = 0;
   out_5054665295847829778[109] = 0;
   out_5054665295847829778[110] = 0;
   out_5054665295847829778[111] = 0;
   out_5054665295847829778[112] = 0;
   out_5054665295847829778[113] = 0;
   out_5054665295847829778[114] = 1;
   out_5054665295847829778[115] = 0;
   out_5054665295847829778[116] = 0;
   out_5054665295847829778[117] = 0;
   out_5054665295847829778[118] = 0;
   out_5054665295847829778[119] = 0;
   out_5054665295847829778[120] = 0;
   out_5054665295847829778[121] = 0;
   out_5054665295847829778[122] = 0;
   out_5054665295847829778[123] = 0;
   out_5054665295847829778[124] = 0;
   out_5054665295847829778[125] = 0;
   out_5054665295847829778[126] = 0;
   out_5054665295847829778[127] = 0;
   out_5054665295847829778[128] = 0;
   out_5054665295847829778[129] = 0;
   out_5054665295847829778[130] = 0;
   out_5054665295847829778[131] = 0;
   out_5054665295847829778[132] = 0;
   out_5054665295847829778[133] = 1;
   out_5054665295847829778[134] = 0;
   out_5054665295847829778[135] = 0;
   out_5054665295847829778[136] = 0;
   out_5054665295847829778[137] = 0;
   out_5054665295847829778[138] = 0;
   out_5054665295847829778[139] = 0;
   out_5054665295847829778[140] = 0;
   out_5054665295847829778[141] = 0;
   out_5054665295847829778[142] = 0;
   out_5054665295847829778[143] = 0;
   out_5054665295847829778[144] = 0;
   out_5054665295847829778[145] = 0;
   out_5054665295847829778[146] = 0;
   out_5054665295847829778[147] = 0;
   out_5054665295847829778[148] = 0;
   out_5054665295847829778[149] = 0;
   out_5054665295847829778[150] = 0;
   out_5054665295847829778[151] = 0;
   out_5054665295847829778[152] = 1;
   out_5054665295847829778[153] = 0;
   out_5054665295847829778[154] = 0;
   out_5054665295847829778[155] = 0;
   out_5054665295847829778[156] = 0;
   out_5054665295847829778[157] = 0;
   out_5054665295847829778[158] = 0;
   out_5054665295847829778[159] = 0;
   out_5054665295847829778[160] = 0;
   out_5054665295847829778[161] = 0;
   out_5054665295847829778[162] = 0;
   out_5054665295847829778[163] = 0;
   out_5054665295847829778[164] = 0;
   out_5054665295847829778[165] = 0;
   out_5054665295847829778[166] = 0;
   out_5054665295847829778[167] = 0;
   out_5054665295847829778[168] = 0;
   out_5054665295847829778[169] = 0;
   out_5054665295847829778[170] = 0;
   out_5054665295847829778[171] = 1;
   out_5054665295847829778[172] = 0;
   out_5054665295847829778[173] = 0;
   out_5054665295847829778[174] = 0;
   out_5054665295847829778[175] = 0;
   out_5054665295847829778[176] = 0;
   out_5054665295847829778[177] = 0;
   out_5054665295847829778[178] = 0;
   out_5054665295847829778[179] = 0;
   out_5054665295847829778[180] = 0;
   out_5054665295847829778[181] = 0;
   out_5054665295847829778[182] = 0;
   out_5054665295847829778[183] = 0;
   out_5054665295847829778[184] = 0;
   out_5054665295847829778[185] = 0;
   out_5054665295847829778[186] = 0;
   out_5054665295847829778[187] = 0;
   out_5054665295847829778[188] = 0;
   out_5054665295847829778[189] = 0;
   out_5054665295847829778[190] = 1;
   out_5054665295847829778[191] = 0;
   out_5054665295847829778[192] = 0;
   out_5054665295847829778[193] = 0;
   out_5054665295847829778[194] = 0;
   out_5054665295847829778[195] = 0;
   out_5054665295847829778[196] = 0;
   out_5054665295847829778[197] = 0;
   out_5054665295847829778[198] = 0;
   out_5054665295847829778[199] = 0;
   out_5054665295847829778[200] = 0;
   out_5054665295847829778[201] = 0;
   out_5054665295847829778[202] = 0;
   out_5054665295847829778[203] = 0;
   out_5054665295847829778[204] = 0;
   out_5054665295847829778[205] = 0;
   out_5054665295847829778[206] = 0;
   out_5054665295847829778[207] = 0;
   out_5054665295847829778[208] = 0;
   out_5054665295847829778[209] = 1;
   out_5054665295847829778[210] = 0;
   out_5054665295847829778[211] = 0;
   out_5054665295847829778[212] = 0;
   out_5054665295847829778[213] = 0;
   out_5054665295847829778[214] = 0;
   out_5054665295847829778[215] = 0;
   out_5054665295847829778[216] = 0;
   out_5054665295847829778[217] = 0;
   out_5054665295847829778[218] = 0;
   out_5054665295847829778[219] = 0;
   out_5054665295847829778[220] = 0;
   out_5054665295847829778[221] = 0;
   out_5054665295847829778[222] = 0;
   out_5054665295847829778[223] = 0;
   out_5054665295847829778[224] = 0;
   out_5054665295847829778[225] = 0;
   out_5054665295847829778[226] = 0;
   out_5054665295847829778[227] = 0;
   out_5054665295847829778[228] = 1;
   out_5054665295847829778[229] = 0;
   out_5054665295847829778[230] = 0;
   out_5054665295847829778[231] = 0;
   out_5054665295847829778[232] = 0;
   out_5054665295847829778[233] = 0;
   out_5054665295847829778[234] = 0;
   out_5054665295847829778[235] = 0;
   out_5054665295847829778[236] = 0;
   out_5054665295847829778[237] = 0;
   out_5054665295847829778[238] = 0;
   out_5054665295847829778[239] = 0;
   out_5054665295847829778[240] = 0;
   out_5054665295847829778[241] = 0;
   out_5054665295847829778[242] = 0;
   out_5054665295847829778[243] = 0;
   out_5054665295847829778[244] = 0;
   out_5054665295847829778[245] = 0;
   out_5054665295847829778[246] = 0;
   out_5054665295847829778[247] = 1;
   out_5054665295847829778[248] = 0;
   out_5054665295847829778[249] = 0;
   out_5054665295847829778[250] = 0;
   out_5054665295847829778[251] = 0;
   out_5054665295847829778[252] = 0;
   out_5054665295847829778[253] = 0;
   out_5054665295847829778[254] = 0;
   out_5054665295847829778[255] = 0;
   out_5054665295847829778[256] = 0;
   out_5054665295847829778[257] = 0;
   out_5054665295847829778[258] = 0;
   out_5054665295847829778[259] = 0;
   out_5054665295847829778[260] = 0;
   out_5054665295847829778[261] = 0;
   out_5054665295847829778[262] = 0;
   out_5054665295847829778[263] = 0;
   out_5054665295847829778[264] = 0;
   out_5054665295847829778[265] = 0;
   out_5054665295847829778[266] = 1;
   out_5054665295847829778[267] = 0;
   out_5054665295847829778[268] = 0;
   out_5054665295847829778[269] = 0;
   out_5054665295847829778[270] = 0;
   out_5054665295847829778[271] = 0;
   out_5054665295847829778[272] = 0;
   out_5054665295847829778[273] = 0;
   out_5054665295847829778[274] = 0;
   out_5054665295847829778[275] = 0;
   out_5054665295847829778[276] = 0;
   out_5054665295847829778[277] = 0;
   out_5054665295847829778[278] = 0;
   out_5054665295847829778[279] = 0;
   out_5054665295847829778[280] = 0;
   out_5054665295847829778[281] = 0;
   out_5054665295847829778[282] = 0;
   out_5054665295847829778[283] = 0;
   out_5054665295847829778[284] = 0;
   out_5054665295847829778[285] = 1;
   out_5054665295847829778[286] = 0;
   out_5054665295847829778[287] = 0;
   out_5054665295847829778[288] = 0;
   out_5054665295847829778[289] = 0;
   out_5054665295847829778[290] = 0;
   out_5054665295847829778[291] = 0;
   out_5054665295847829778[292] = 0;
   out_5054665295847829778[293] = 0;
   out_5054665295847829778[294] = 0;
   out_5054665295847829778[295] = 0;
   out_5054665295847829778[296] = 0;
   out_5054665295847829778[297] = 0;
   out_5054665295847829778[298] = 0;
   out_5054665295847829778[299] = 0;
   out_5054665295847829778[300] = 0;
   out_5054665295847829778[301] = 0;
   out_5054665295847829778[302] = 0;
   out_5054665295847829778[303] = 0;
   out_5054665295847829778[304] = 1;
   out_5054665295847829778[305] = 0;
   out_5054665295847829778[306] = 0;
   out_5054665295847829778[307] = 0;
   out_5054665295847829778[308] = 0;
   out_5054665295847829778[309] = 0;
   out_5054665295847829778[310] = 0;
   out_5054665295847829778[311] = 0;
   out_5054665295847829778[312] = 0;
   out_5054665295847829778[313] = 0;
   out_5054665295847829778[314] = 0;
   out_5054665295847829778[315] = 0;
   out_5054665295847829778[316] = 0;
   out_5054665295847829778[317] = 0;
   out_5054665295847829778[318] = 0;
   out_5054665295847829778[319] = 0;
   out_5054665295847829778[320] = 0;
   out_5054665295847829778[321] = 0;
   out_5054665295847829778[322] = 0;
   out_5054665295847829778[323] = 1;
}
void h_4(double *state, double *unused, double *out_8341578666833004235) {
   out_8341578666833004235[0] = state[6] + state[9];
   out_8341578666833004235[1] = state[7] + state[10];
   out_8341578666833004235[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_7299505023931450010) {
   out_7299505023931450010[0] = 0;
   out_7299505023931450010[1] = 0;
   out_7299505023931450010[2] = 0;
   out_7299505023931450010[3] = 0;
   out_7299505023931450010[4] = 0;
   out_7299505023931450010[5] = 0;
   out_7299505023931450010[6] = 1;
   out_7299505023931450010[7] = 0;
   out_7299505023931450010[8] = 0;
   out_7299505023931450010[9] = 1;
   out_7299505023931450010[10] = 0;
   out_7299505023931450010[11] = 0;
   out_7299505023931450010[12] = 0;
   out_7299505023931450010[13] = 0;
   out_7299505023931450010[14] = 0;
   out_7299505023931450010[15] = 0;
   out_7299505023931450010[16] = 0;
   out_7299505023931450010[17] = 0;
   out_7299505023931450010[18] = 0;
   out_7299505023931450010[19] = 0;
   out_7299505023931450010[20] = 0;
   out_7299505023931450010[21] = 0;
   out_7299505023931450010[22] = 0;
   out_7299505023931450010[23] = 0;
   out_7299505023931450010[24] = 0;
   out_7299505023931450010[25] = 1;
   out_7299505023931450010[26] = 0;
   out_7299505023931450010[27] = 0;
   out_7299505023931450010[28] = 1;
   out_7299505023931450010[29] = 0;
   out_7299505023931450010[30] = 0;
   out_7299505023931450010[31] = 0;
   out_7299505023931450010[32] = 0;
   out_7299505023931450010[33] = 0;
   out_7299505023931450010[34] = 0;
   out_7299505023931450010[35] = 0;
   out_7299505023931450010[36] = 0;
   out_7299505023931450010[37] = 0;
   out_7299505023931450010[38] = 0;
   out_7299505023931450010[39] = 0;
   out_7299505023931450010[40] = 0;
   out_7299505023931450010[41] = 0;
   out_7299505023931450010[42] = 0;
   out_7299505023931450010[43] = 0;
   out_7299505023931450010[44] = 1;
   out_7299505023931450010[45] = 0;
   out_7299505023931450010[46] = 0;
   out_7299505023931450010[47] = 1;
   out_7299505023931450010[48] = 0;
   out_7299505023931450010[49] = 0;
   out_7299505023931450010[50] = 0;
   out_7299505023931450010[51] = 0;
   out_7299505023931450010[52] = 0;
   out_7299505023931450010[53] = 0;
}
void h_10(double *state, double *unused, double *out_4586371493724652385) {
   out_4586371493724652385[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_4586371493724652385[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_4586371493724652385[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_6485080888306576205) {
   out_6485080888306576205[0] = 0;
   out_6485080888306576205[1] = 9.8100000000000005*cos(state[1]);
   out_6485080888306576205[2] = 0;
   out_6485080888306576205[3] = 0;
   out_6485080888306576205[4] = -state[8];
   out_6485080888306576205[5] = state[7];
   out_6485080888306576205[6] = 0;
   out_6485080888306576205[7] = state[5];
   out_6485080888306576205[8] = -state[4];
   out_6485080888306576205[9] = 0;
   out_6485080888306576205[10] = 0;
   out_6485080888306576205[11] = 0;
   out_6485080888306576205[12] = 1;
   out_6485080888306576205[13] = 0;
   out_6485080888306576205[14] = 0;
   out_6485080888306576205[15] = 1;
   out_6485080888306576205[16] = 0;
   out_6485080888306576205[17] = 0;
   out_6485080888306576205[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_6485080888306576205[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_6485080888306576205[20] = 0;
   out_6485080888306576205[21] = state[8];
   out_6485080888306576205[22] = 0;
   out_6485080888306576205[23] = -state[6];
   out_6485080888306576205[24] = -state[5];
   out_6485080888306576205[25] = 0;
   out_6485080888306576205[26] = state[3];
   out_6485080888306576205[27] = 0;
   out_6485080888306576205[28] = 0;
   out_6485080888306576205[29] = 0;
   out_6485080888306576205[30] = 0;
   out_6485080888306576205[31] = 1;
   out_6485080888306576205[32] = 0;
   out_6485080888306576205[33] = 0;
   out_6485080888306576205[34] = 1;
   out_6485080888306576205[35] = 0;
   out_6485080888306576205[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_6485080888306576205[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_6485080888306576205[38] = 0;
   out_6485080888306576205[39] = -state[7];
   out_6485080888306576205[40] = state[6];
   out_6485080888306576205[41] = 0;
   out_6485080888306576205[42] = state[4];
   out_6485080888306576205[43] = -state[3];
   out_6485080888306576205[44] = 0;
   out_6485080888306576205[45] = 0;
   out_6485080888306576205[46] = 0;
   out_6485080888306576205[47] = 0;
   out_6485080888306576205[48] = 0;
   out_6485080888306576205[49] = 0;
   out_6485080888306576205[50] = 1;
   out_6485080888306576205[51] = 0;
   out_6485080888306576205[52] = 0;
   out_6485080888306576205[53] = 1;
}
void h_13(double *state, double *unused, double *out_5448281043111622753) {
   out_5448281043111622753[0] = state[3];
   out_5448281043111622753[1] = state[4];
   out_5448281043111622753[2] = state[5];
}
void H_13(double *state, double *unused, double *out_4087231198599117209) {
   out_4087231198599117209[0] = 0;
   out_4087231198599117209[1] = 0;
   out_4087231198599117209[2] = 0;
   out_4087231198599117209[3] = 1;
   out_4087231198599117209[4] = 0;
   out_4087231198599117209[5] = 0;
   out_4087231198599117209[6] = 0;
   out_4087231198599117209[7] = 0;
   out_4087231198599117209[8] = 0;
   out_4087231198599117209[9] = 0;
   out_4087231198599117209[10] = 0;
   out_4087231198599117209[11] = 0;
   out_4087231198599117209[12] = 0;
   out_4087231198599117209[13] = 0;
   out_4087231198599117209[14] = 0;
   out_4087231198599117209[15] = 0;
   out_4087231198599117209[16] = 0;
   out_4087231198599117209[17] = 0;
   out_4087231198599117209[18] = 0;
   out_4087231198599117209[19] = 0;
   out_4087231198599117209[20] = 0;
   out_4087231198599117209[21] = 0;
   out_4087231198599117209[22] = 1;
   out_4087231198599117209[23] = 0;
   out_4087231198599117209[24] = 0;
   out_4087231198599117209[25] = 0;
   out_4087231198599117209[26] = 0;
   out_4087231198599117209[27] = 0;
   out_4087231198599117209[28] = 0;
   out_4087231198599117209[29] = 0;
   out_4087231198599117209[30] = 0;
   out_4087231198599117209[31] = 0;
   out_4087231198599117209[32] = 0;
   out_4087231198599117209[33] = 0;
   out_4087231198599117209[34] = 0;
   out_4087231198599117209[35] = 0;
   out_4087231198599117209[36] = 0;
   out_4087231198599117209[37] = 0;
   out_4087231198599117209[38] = 0;
   out_4087231198599117209[39] = 0;
   out_4087231198599117209[40] = 0;
   out_4087231198599117209[41] = 1;
   out_4087231198599117209[42] = 0;
   out_4087231198599117209[43] = 0;
   out_4087231198599117209[44] = 0;
   out_4087231198599117209[45] = 0;
   out_4087231198599117209[46] = 0;
   out_4087231198599117209[47] = 0;
   out_4087231198599117209[48] = 0;
   out_4087231198599117209[49] = 0;
   out_4087231198599117209[50] = 0;
   out_4087231198599117209[51] = 0;
   out_4087231198599117209[52] = 0;
   out_4087231198599117209[53] = 0;
}
void h_14(double *state, double *unused, double *out_1295172670072544638) {
   out_1295172670072544638[0] = state[6];
   out_1295172670072544638[1] = state[7];
   out_1295172670072544638[2] = state[8];
}
void H_14(double *state, double *unused, double *out_3336264167591965481) {
   out_3336264167591965481[0] = 0;
   out_3336264167591965481[1] = 0;
   out_3336264167591965481[2] = 0;
   out_3336264167591965481[3] = 0;
   out_3336264167591965481[4] = 0;
   out_3336264167591965481[5] = 0;
   out_3336264167591965481[6] = 1;
   out_3336264167591965481[7] = 0;
   out_3336264167591965481[8] = 0;
   out_3336264167591965481[9] = 0;
   out_3336264167591965481[10] = 0;
   out_3336264167591965481[11] = 0;
   out_3336264167591965481[12] = 0;
   out_3336264167591965481[13] = 0;
   out_3336264167591965481[14] = 0;
   out_3336264167591965481[15] = 0;
   out_3336264167591965481[16] = 0;
   out_3336264167591965481[17] = 0;
   out_3336264167591965481[18] = 0;
   out_3336264167591965481[19] = 0;
   out_3336264167591965481[20] = 0;
   out_3336264167591965481[21] = 0;
   out_3336264167591965481[22] = 0;
   out_3336264167591965481[23] = 0;
   out_3336264167591965481[24] = 0;
   out_3336264167591965481[25] = 1;
   out_3336264167591965481[26] = 0;
   out_3336264167591965481[27] = 0;
   out_3336264167591965481[28] = 0;
   out_3336264167591965481[29] = 0;
   out_3336264167591965481[30] = 0;
   out_3336264167591965481[31] = 0;
   out_3336264167591965481[32] = 0;
   out_3336264167591965481[33] = 0;
   out_3336264167591965481[34] = 0;
   out_3336264167591965481[35] = 0;
   out_3336264167591965481[36] = 0;
   out_3336264167591965481[37] = 0;
   out_3336264167591965481[38] = 0;
   out_3336264167591965481[39] = 0;
   out_3336264167591965481[40] = 0;
   out_3336264167591965481[41] = 0;
   out_3336264167591965481[42] = 0;
   out_3336264167591965481[43] = 0;
   out_3336264167591965481[44] = 1;
   out_3336264167591965481[45] = 0;
   out_3336264167591965481[46] = 0;
   out_3336264167591965481[47] = 0;
   out_3336264167591965481[48] = 0;
   out_3336264167591965481[49] = 0;
   out_3336264167591965481[50] = 0;
   out_3336264167591965481[51] = 0;
   out_3336264167591965481[52] = 0;
   out_3336264167591965481[53] = 0;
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
void pose_err_fun(double *nom_x, double *delta_x, double *out_5570424995159241213) {
  err_fun(nom_x, delta_x, out_5570424995159241213);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_4177606764192039687) {
  inv_err_fun(nom_x, true_x, out_4177606764192039687);
}
void pose_H_mod_fun(double *state, double *out_5994720664739020871) {
  H_mod_fun(state, out_5994720664739020871);
}
void pose_f_fun(double *state, double dt, double *out_1369284966286519620) {
  f_fun(state,  dt, out_1369284966286519620);
}
void pose_F_fun(double *state, double dt, double *out_5054665295847829778) {
  F_fun(state,  dt, out_5054665295847829778);
}
void pose_h_4(double *state, double *unused, double *out_8341578666833004235) {
  h_4(state, unused, out_8341578666833004235);
}
void pose_H_4(double *state, double *unused, double *out_7299505023931450010) {
  H_4(state, unused, out_7299505023931450010);
}
void pose_h_10(double *state, double *unused, double *out_4586371493724652385) {
  h_10(state, unused, out_4586371493724652385);
}
void pose_H_10(double *state, double *unused, double *out_6485080888306576205) {
  H_10(state, unused, out_6485080888306576205);
}
void pose_h_13(double *state, double *unused, double *out_5448281043111622753) {
  h_13(state, unused, out_5448281043111622753);
}
void pose_H_13(double *state, double *unused, double *out_4087231198599117209) {
  H_13(state, unused, out_4087231198599117209);
}
void pose_h_14(double *state, double *unused, double *out_1295172670072544638) {
  h_14(state, unused, out_1295172670072544638);
}
void pose_H_14(double *state, double *unused, double *out_3336264167591965481) {
  H_14(state, unused, out_3336264167591965481);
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
